"""
fix_ipa_extensions.py — nettoie les extensions d'app d'un IPA pour SideStore.

Corrige l'erreur d'installation :

    Failed to set app extension placeholders for com.exemple.app.<TEAMID>
    IXErrorDomain Code=8 "Attempted to set app extension placeholder promise
    with bundle ID com.exemple.app.uneextension that does not match required
    prefix of com.exemple.app.<TEAMID>."  NSLocalizedFailureReason=Mismatched
    bundle IDs.

Deux causes distinctes produisent ce message, et ce script traite les deux.

1. Extensions reellement presentes dans `Extensions/`
   SideStore re-signe l'app avec un bundle id suffixe du team id
   (com.exemple.app -> com.exemple.app.ABCDE12345), et doit re-prefixer
   chaque extension en consequence. Son enumerateur ne parcourt que
   `PlugIns/` : les .appex ranges dans `Extensions/` (ExtensionKit)
   gardent leur id d'origine, iOS constate que le prefixe ne colle pas
   et refuse l'installation. Les .appex de `PlugIns/` sont correctement
   traites, on n'y touche donc pas tant qu'ils existent vraiment.

2. Extensions deja supprimees mais toujours declarees dans la signature
   Beaucoup d'IPA tweakees sont livrees avec les .appex retires de
   l'archive alors que `_CodeSignature/CodeResources` continue de les
   lister (entrees `files`/`files2` et regles `nested` de `rules`/`rules2`).
   Le manifeste scelle reste donc la seule source qui declare une
   extension inexistante, et c'est elle qui alimente la promesse de
   placeholder rejetee par iOS. Supprimer les fichiers sans nettoyer le
   manifeste ne suffit pas : c'est precisement ce cas qui laisse une IPA
   incoherente avec elle-meme.

Le script est volontairement limite a ce perimetre : il ne touche a aucun
Mach-O. Si l'IPA a aussi besoin du re-layout __LINKEDIT (assertion ldid),
enchainer avec fix_ipa.py.

Usage :
    python3 fix_ipa_extensions.py -s /chemin/vers/app.ipa

L'IPA d'origine est remplace en place par la version nettoyee. Si rien
n'est a nettoyer, le fichier n'est pas reecrit.
"""
import argparse
import os
import plistlib
import re
import shutil
import sys
import tempfile
import zipfile

# Taille des blocs de recopie entree par entree. Les IPA depassent
# couramment 300 Mo et le binaire principal peut peser plus de 200 Mo a
# lui seul : on streame pour ne jamais le charger entierement en RAM.
COPY_CHUNK = 8 * 1024 * 1024

CODE_RESOURCES = '_CodeSignature/CodeResources'

# Metacaracteres qui disqualifient une cle de `rules`/`rules2` comme
# chemin litteral. Le `\.` echappe est tolere (c'est ainsi que codesign
# ecrit les regles nested : ^Extensions/Foo\.appex/).
_REGEX_META = re.compile(r'(?<!\\)[.*+?\[\]()|$^{}]')


def find_app_prefix(names):
    """Retourne le prefixe du bundle principal, ex 'Payload/MonApp.app/'.

    On exige exactement deux separateurs pour ignorer les .app imbriques
    (extensions, Watch app) qui ne sont pas le bundle principal.
    """
    for name in names:
        if name.startswith('Payload/') and name.endswith('.app/Info.plist'):
            if name.count('/') == 2:
                return name.rsplit('/', 1)[0] + '/'
    raise RuntimeError("aucun bundle Payload/*.app/Info.plist trouve dans l'IPA")


def rule_to_literal(key):
    """Convertit une cle de regle en chemin litteral, ou None.

    Les regles nested de codesign sont des regex ancrees du type
    `^Extensions/Foo\\.appex/`. Une cle qui contient d'autres
    metacaracteres est une regle generique (ex `^.*\\.lproj/`) : on la
    laisse tranquille, elle ne designe pas un bundle precis.
    """
    if not key.startswith('^'):
        return None
    body = key[1:]
    if _REGEX_META.search(body):
        return None
    return body.replace('\\.', '.').rstrip('/')


def path_survives(path, survivors, survivor_dirs):
    """True si `path` designe un fichier ou un dossier encore present."""
    if path in survivors:
        return True
    return path in survivor_dirs


def clean_code_resources(raw, survivors, survivor_dirs):
    """Purge du manifeste toute reference a un chemin disparu.

    Retourne (nouveau_contenu, liste_des_cles_supprimees), ou
    (None, []) si le manifeste est illisible ou deja coherent.
    """
    try:
        plist = plistlib.loads(raw)
    except Exception as e:
        print(f"    [!] CodeResources illisible ({e}), laisse tel quel")
        return None, []

    removed = []

    for section in ('files', 'files2'):
        entries = plist.get(section)
        if not isinstance(entries, dict):
            continue
        for key in list(entries):
            if not path_survives(key, survivors, survivor_dirs):
                del entries[key]
                removed.append(f'{section}:{key}')

    for section in ('rules', 'rules2'):
        entries = plist.get(section)
        if not isinstance(entries, dict):
            continue
        for key, value in list(entries.items()):
            # Seules les regles `nested` declarent un bundle imbrique.
            # Les autres (^Base\.lproj/, ^.*\.lproj/, ^Info\.plist$...)
            # font partie du jeu de regles standard de codesign et
            # restent valides meme quand le chemin vise n'existe pas.
            if not (isinstance(value, dict) and value.get('nested')):
                continue
            literal = rule_to_literal(key)
            if literal is None:
                continue
            if not path_survives(literal, survivors, survivor_dirs):
                del entries[key]
                removed.append(f'{section}:{key}')

    if not removed:
        return None, []
    return plistlib.dumps(plist, fmt=plistlib.FMT_XML), removed


def copy_entry(zin, zout, item):
    """Recopie une entree telle quelle, attributs POSIX compris.

    On reutilise le ZipInfo source : sans ca le bit d'execution du
    binaire principal est perdu et l'app ne se lance plus apres
    re-signature.
    """
    if item.is_dir():
        zout.writestr(item, b'')
        return
    with zin.open(item) as src, zout.open(item, 'w') as dst:
        shutil.copyfileobj(src, dst, COPY_CHUNK)


def patch(ipa_path):
    ipa_path = os.path.abspath(ipa_path)

    with zipfile.ZipFile(ipa_path) as zin:
        items = zin.infolist()
        app = find_app_prefix(zin.namelist())
        print(f"[+] bundle : {app}")

        ext_prefix = app + 'Extensions/'
        plugins_prefix = app + 'PlugIns/'

        # 1) Entrees a retirer de l'archive : tout ce qui vit sous
        #    Extensions/, dossier compris. On ne touche pas a PlugIns/
        #    tant qu'il a du contenu (SideStore le gere correctement).
        real_extensions = sorted({
            it.filename[len(ext_prefix):].split('/')[0]
            for it in items
            if it.filename.startswith(ext_prefix) and it.filename != ext_prefix
        })
        plugins_has_content = any(
            it.filename.startswith(plugins_prefix) and it.filename != plugins_prefix
            for it in items
        )

        dropped = set()
        for it in items:
            name = it.filename
            if name == ext_prefix or name.startswith(ext_prefix):
                dropped.add(name)
            elif name == plugins_prefix and not plugins_has_content:
                # Dossier vide laisse par un strip precedent : sans
                # interet, et il entretient la confusion au diagnostic.
                dropped.add(name)

        if real_extensions:
            for name in real_extensions:
                print(f"[+] extension retiree de Extensions/ : {name}")
        elif ext_prefix in dropped:
            print("[+] dossier Extensions/ vide retire")

        # 2) Ce qui survit, en chemins relatifs au bundle, pour confronter
        #    le manifeste a la realite de l'archive.
        survivors = set()
        survivor_dirs = set()
        for it in items:
            name = it.filename
            if name in dropped or not name.startswith(app):
                continue
            rel = name[len(app):]
            if not rel:
                continue
            if it.is_dir():
                survivor_dirs.add(rel.rstrip('/'))
                continue
            survivors.add(rel)
            # Les dossiers ne sont pas toujours presents comme entrees
            # propres dans le zip : on les reconstruit depuis les chemins.
            parts = rel.split('/')[:-1]
            for i in range(1, len(parts) + 1):
                survivor_dirs.add('/'.join(parts[:i]))

        # 3) Manifeste de signature.
        new_manifest = None
        cr_name = app + CODE_RESOURCES
        if cr_name in zin.namelist():
            new_manifest, removed = clean_code_resources(
                zin.read(cr_name), survivors, survivor_dirs,
            )
            if removed:
                nested = sorted({
                    m.split(':', 1)[1].lstrip('^').replace('\\.', '.').rstrip('/')
                    for m in removed
                    if m.startswith(('rules:', 'rules2:'))
                })
                print(f"[+] CodeResources : {len(removed)} reference(s) fantome(s) purgee(s)")
                for n in nested:
                    print(f"    bundle imbrique declare a tort : {n}")
            else:
                print("[+] CodeResources : deja coherent")
        else:
            print("[!] pas de _CodeSignature/CodeResources dans le bundle")

        if not dropped and new_manifest is None:
            print("[=] rien a nettoyer, IPA laisse intact")
            return

        # 4) Reecriture. Le temporaire est pose dans le dossier de
        #    destination pour que os.replace soit un vrai rename atomique
        #    et puisse ecraser un fichier dont on n'est pas proprietaire.
        out_dir = os.path.dirname(ipa_path) or '.'
        tmp_fd, tmp_ipa = tempfile.mkstemp(
            prefix='.fix-ipa-ext-', suffix='.ipa.tmp', dir=out_dir,
        )
        os.close(tmp_fd)
        print("[+] repack...")
        try:
            with zipfile.ZipFile(tmp_ipa, 'w', allowZip64=True) as zout:
                for it in items:
                    if it.filename in dropped:
                        continue
                    if new_manifest is not None and it.filename == cr_name:
                        info = zipfile.ZipInfo(it.filename, date_time=it.date_time)
                        info.compress_type = it.compress_type
                        info.external_attr = it.external_attr
                        info.create_system = it.create_system
                        zout.writestr(info, new_manifest)
                        continue
                    copy_entry(zin, zout, it)
            # mkstemp cree en 0600 : illisible pour les autres uid du
            # conteneur (service de fichiers statiques, parse_ipa).
            os.chmod(tmp_ipa, 0o644)
            os.replace(tmp_ipa, ipa_path)
        except Exception:
            try:
                os.unlink(tmp_ipa)
            except OSError:
                pass
            raise

    print(f"[+] remplace en place : {ipa_path}")


def main():
    ap = argparse.ArgumentParser(
        description="Nettoie les extensions d'app d'un IPA pour SideStore "
                    "(Extensions/ + references fantomes dans CodeResources)"
    )
    ap.add_argument('-s', '--source', required=True,
                    help="chemin vers l'IPA a patcher (remplace en place)")
    args = ap.parse_args()

    if not os.path.isfile(args.source):
        print(f"fichier introuvable: {args.source}", file=sys.stderr)
        sys.exit(1)

    patch(args.source)


if __name__ == '__main__':
    main()
