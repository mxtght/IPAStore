# `fix_ipa_extensions.py` — nettoyage des extensions d'app

Patch léger qui traite l'erreur d'installation SideStore `Mismatched bundle IDs` sans toucher au moindre Mach-O. **Remplace l'IPA d'origine en place.**

```bash
python3 fix_ipa_extensions.py -s /chemin/vers/app.ipa
```

---

## Place dans la famille des patchs

| Étape | `fix_ipa.py` | `fix_ipa_scinsta.py` | `fix_ipa_extensions.py` |
|---|---|---|---|
| Re-layout `__LINKEDIT` des Mach-O | oui | oui | non |
| Suppression de `Extensions/` | non | oui | oui |
| Purge des références fantômes dans `_CodeSignature/CodeResources` | non | non | oui |
| Dépendance à `lief` | oui | oui | non (stdlib seule) |
| Générique (pas seulement Instagram) | oui | non | oui |

À utiliser quand le problème est **uniquement** celui des extensions. Si l'IPA a aussi besoin du re-layout Mach-O (assertion `ldid.cpp(1461)`), enchaîner avec `fix_ipa.py` depuis l'onglet Patch, les deux scripts sont indépendants et composables.

---

## Les deux cas traités

### 1. Extensions réellement présentes dans `Extensions/`

C'est le cas déjà décrit dans [`patch_fix_ipa_scinsta.md`](patch_fix_ipa_scinsta.md). SideStore re-signe l'app avec un bundle id suffixé du team id (`com.exemple.app` devient `com.exemple.app.ABCDE12345`) et doit re-préfixer chaque extension en conséquence. Son énumérateur ne parcourt que `PlugIns/`, donc les `.appex` rangés dans `Extensions/` (ExtensionKit, iOS 15+) gardent leur identifiant d'origine. iOS constate que le préfixe ne correspond pas et refuse :

```
IXErrorDomain Code=8
Attempted to set app extension placeholder promise with bundle ID
com.exemple.app.uneextension that does not match required prefix
of com.exemple.app.ABCDE12345. for parent
Mismatched bundle IDs.
```

Le script supprime tout le contenu de `Extensions/`, dossier compris. `PlugIns/` est laissé intact tant qu'il contient quelque chose : SideStore le traite correctement, et le supprimer ne fait que perdre des fonctionnalités pour rien.

L'option « remove app extensions » proposée par SideStore au moment de l'installation ne couvre que `PlugIns/`, elle ne remplace donc pas ce patch.

### 2. Extensions déjà retirées mais toujours déclarées dans la signature

Beaucoup d'IPAs tweakées circulent avec les `.appex` supprimés de l'archive alors que `_CodeSignature/CodeResources` continue de les lister. Le manifeste scellé décrit alors un bundle qui n'existe plus.

Exemple relevé sur un Ryukgram 449.0.0 : `Extensions/` et `PlugIns/` présents mais vides, et le manifeste référençant encore 442 fichiers répartis sur 8 extensions fantômes (`InstagramExtensionLockScreenCamera.appex`, `InstagramWidgetExtension.appex`, `InstagramNotificationExtension.appex`, etc.).

Le script purge du manifeste :

- les entrées de `files` et `files2` dont le chemin n'existe plus dans l'archive ;
- les règles de `rules` et `rules2` portant le drapeau `nested` et visant un chemin disparu.

Les règles génériques du jeu standard de codesign (`^Base\.lproj/`, `^.*\.lproj/`, `^Info\.plist$`...) sont conservées même quand le chemin visé n'existe pas dans l'app : elles font partie du jeu de règles par défaut et une règle qui ne correspond à rien reste valide. Seul le drapeau `nested` distingue de façon fiable une déclaration de bundle imbriqué.

---

## Ce que le script ne fait pas

Il ne corrige **pas** une erreur `Mismatched bundle IDs` dont la source est l'appareil plutôt que le fichier. Si l'identifiant d'extension cité dans le message n'apparaît nulle part dans l'IPA, le rejet vient d'un enregistrement résiduel côté iOS ou d'un bundle mis en cache par SideStore, et aucun patch du fichier n'y changera quoi que ce soit.

Pour trancher, chercher l'identifiant exact dans le contenu décompressé de l'IPA :

```bash
python3 - "$IPA" <<'PY'
import sys, zipfile
needle = b"com.exemple.app.uneextension"
with zipfile.ZipFile(sys.argv[1]) as z:
    for it in z.infolist():
        if not it.is_dir() and needle in z.read(it):
            print(it.filename)
PY
```

Aucun résultat signifie que le problème n'est pas dans le fichier.

---

## Garanties de la réécriture

| Point | Traitement |
|---|---|
| Permissions POSIX | le `ZipInfo` source est réutilisé pour chaque entrée, le bit d'exécution du binaire principal est préservé |
| Mémoire | recopie en flux par blocs de 8 Mio, le binaire principal (plus de 200 Mo) n'est jamais chargé entièrement |
| Atomicité | écriture dans un temporaire du **même dossier** que la destination, puis `os.replace` |
| Permissions du résultat | `0644`, lisible par les autres uid du conteneur (service de fichiers statiques, `parse_ipa`) |
| Cas sans changement | si rien n'est à nettoyer, le fichier n'est pas réécrit du tout |

---

## Après exécution depuis l'onglet Patch

`size` et `sha256` de la version sont recalculés en base par `app/routes/patches.py`, donc `source.json` reste aligné sur le fichier réel.
