# Easy Scraping : Scraper Générique

Outil Python de génération de leads : identifie des entreprises d'un
secteur donné dans une ville/pays donné, et tente d'y trouver le nom et le
poste du ou des décideurs (propriétaire, directeur, gérant...) à partir de
sources publiques. Le résultat est exporté dans un fichier Excel prêt à
l'emploi.

Le script est **100% générique** : le même code fonctionne pour une
clinique à Bafoussam, un hôtel à Douala, un restaurant à Lyon,
etc.  seuls les paramètres d'entrée changent.

---

## Sommaire

- [Fonctionnalités](#fonctionnalités)
- [Architecture](#architecture)
- [Prérequis](#prérequis)
- [Installation](#installation)
- [Configuration d'Ollama (optionnel)](#configuration-dollama-optionnel)
- [Utilisation](#utilisation)
- [Format de sortie](#format-de-sortie)
- [Structure du projet](#structure-du-projet)
- [Limites connues](#limites-connues)
- [Considérations éthiques et légales](#considérations-éthiques-et-légales)
- [Dépannage](#dépannage)
- [Licence](#licence)
- [Auteur](#Auteur)

---

## Fonctionnalités

- Recherche d'entreprises par type de business + localisation, via
  **OpenStreetMap** (Overpass API + Nominatim), gratuit, sans clé API,
  sans quota restrictif.
- Mapping automatique du type de business vers les tags OpenStreetMap et
  vers les mots-clés de rôles décideurs pertinents (extensible facilement).
- Scraping du site officiel de chaque entreprise (pages `/a-propos`,
  `/equipe`, `/direction`, `/contact`...) avec respect de `robots.txt` et
  délai entre requêtes avec **Requests + BeautifulSoup**.
- Rendu JavaScript en repli via **Playwright**, pour les sites qui ne
  livrent presque rien en HTML statique.
- Extraction du nom et du poste du décideur par **LLM local (Ollama +**
  **Qwen3 4B)**, avec repli automatique sur des règles regex si Ollama n'est
  pas disponible.
- Export **Excel** (`.xlsx`) avec 15 colonnes structurées, dédoublonnage
  automatique, et gestion d'erreurs/logs à chaque étape.
- Génération d'un lien de recherche LinkedIn (vérification manuelle) plutôt
  qu'un scraping automatisé de profils (voir la section éthique/légale).

## Architecture

```
Ville/Pays ──► Nominatim (géocodage) ──► bounding box
                                              │
Type de business ──► mapping tags OSM ──► Overpass API ──► liste d'entreprises
                                              │                (nom, adresse,
                                              │                 téléphone, site web)
                                              ▼
                                    Site web officiel (si disponible)
                                              │
                              requests + BeautifulSoup (HTML statique)
                                              │
                              contenu insuffisant ? ──► Playwright (rendu JS)
                                              │
                              Ollama + Qwen3 4B (extraction décideur)
                                              │
                              Ollama indisponible ? ──► repli regex
                                              │
                                              ▼
                                    Export Excel (pandas + openpyxl)
```

## Prérequis

- Python 3.10 ou supérieur
- Git (pour cloner le dépôt)
- [Ollama](https://ollama.com) (optionnel, recommandé pour de meilleurs
  résultats d'extraction)
- Une connexion internet stable (Overpass/Nominatim, sites scrapés)

## Installation

### 1. Cloner le dépôt

```bash
git clone https://github.com/mwa1310/easyscraping.git
cd easyscraping
```

### 2. Créer et activer un environnement virtuel

**Windows (PowerShell / invite de commandes) :**
```bash
python -m venv venv
venv\Scripts\activate
```

**macOS / Linux :**
```bash
python3 -m venv venv
source venv/bin/activate
```

Une fois activé, l'invite de commande doit afficher `(venv)` au début de
la ligne. Toutes les commandes suivantes doivent être exécutées avec
l'environnement virtuel **activé**.

> Pour désactiver l'environnement virtuel à tout moment : `deactivate`

### 3. Installer les dépendances

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Installer le navigateur headless pour Playwright

```bash
playwright install chromium
```

> Ce téléchargement fait environ 180 Mo. Sur une connexion instable, il
> peut échouer (`ECONNRESET`, `ENOTFOUND`) alors, réessayez, ou passez cette
> étape : le script fonctionne sans Playwright, avec une couverture
> réduite sur les sites nécessitant du rendu JavaScript.

## Configuration d'Ollama (optionnel)

Ollama permet une extraction du décideur bien plus fiable qu'une simple
détection par règles. Sans lui, le script reste pleinement fonctionnel
mais bascule automatiquement sur un mode de secours moins précis.

```bash
# 1. Installer Ollama : https://ollama.com
# 2. Télécharger le modèle utilisé par le script
ollama pull qwen3:4b

# 3. Vérifier l'installation
ollama list
```

## Utilisation

Avec l'environnement virtuel activé :

```bash
python main.py
```

Le script demande interactivement trois paramètres :

| Paramètre           | Exemple                          |
|---------------------|-----------------------------------|
| Type de business    | `clinique`, `hotel`, `restaurant` |
| Ville ou pays        | `Bafoussam`, `Cameroun`, `Lyon`  |
| 2 rôles prioritaires | `Proprietaire`, `Gerant`         |

Un fichier `leads_<business>_<location>.xlsx` est généré dans le dossier
courant.

Si Overpass ne trouve aucune entreprise (zone peu cartographiée sur
OpenStreetMap), le script propose un mode de repli : fournir un fichier
`.txt` contenant une URL d'entreprise par ligne.

## Format de sortie

Le fichier Excel produit contient les colonnes suivantes :

| Colonne                     | Description                                    |
|------------------------------|-------------------------------------------------|
| `Nom_Entreprise`             | Nom de l'entreprise                             |
| `Type_Business`               | Type de business (paramètre d'entrée)          |
| `Adresse`                    | Adresse (OpenStreetMap ou déduite du site)     |
| `Telephone_Entreprise`        | Téléphone général de l'entreprise              |
| `Email_Entreprise`            | Email général de l'entreprise                  |
| `Site_Web`                   | URL du site officiel                            |
| `DecisionMaker1_Nom_Prenom`   | Nom du décideur prioritaire (ROLES_TO_FIND[0]) |
| `DecisionMaker1_Poste`        | Poste du décideur prioritaire                  |
| `DecisionMaker1_LinkedIn`     | Lien de recherche LinkedIn (vérif. manuelle)   |
| `DecisionMaker1_Telephone`    | Téléphone direct du décideur (rarement rempli) |
| `DecisionMaker2_Nom_Prenom`   | Nom du décideur secondaire (ROLES_TO_FIND[1])  |
| `DecisionMaker2_Poste`        | Poste du décideur secondaire                   |
| `DecisionMaker2_LinkedIn`     | Lien de recherche LinkedIn (vérif. manuelle)   |
| `DecisionMaker2_Telephone`    | Téléphone direct du décideur (rarement rempli) |
| `Source_URL`                 | URL source utilisée pour l'extraction          |

Une cellule vide signifie que l'information n'a pas été trouvée
publiquement, ce n'est pas nécessairement une erreur du script.

## Structure du projet

```
.
├── main.py                # Script principal
├── requirements.txt        # Dépendances Python
└── README.md
```

## Limites connues

- **Couverture OpenStreetMap variable** selon les zones géographiques :
  certaines villes/quartiers sont peu cartographiés, ce qui limite le
  nombre d'entreprises trouvées automatiquement.
- **Qwen3 4B est un petit modèle** : suffisant pour du texte explicite,
  mais des erreurs restent possibles sur des formulations ambiguës. Le
  texte envoyé est tronqué à 4000 caractères par page.
- **Conventions de pages non universelles** : le script essaie des chemins
  courants (`/a-propos`, `/equipe`...) mais un site avec des URLs
  atypiques ne sera pas détecté.
- **Aucune extraction depuis des images** : si un nom/poste est affiché
  uniquement sous forme d'image (et non de texte HTML), il ne sera pas
  détecté.
- **Téléphone individuel des décideurs** : rarement publié séparément de
  celui de l'entreprise ; laissé vide par prudence anti-faux-positifs.

## Considérations éthiques et légales

Ce projet est conçu pour respecter les bonnes pratiques de scraping et la
protection des données personnelles :

- **`robots.txt` respecté** avant chaque requête sur un site tiers.
- **Délai entre requêtes** (`time.sleep`) pour ne pas surcharger les
  serveurs scrapés.
- **Aucune donnée privée** : seules des informations publiquement
  accessibles sont collectées (pas d'authentification, pas de
  contournement de protection).
- **Pas de scraping LinkedIn automatisé.** Les CGU de LinkedIn interdisent
  explicitement le scraping de profils, et LinkedIn a engagé des
  poursuites contre des sociétés qui le faisaient (ex. *hiQ Labs vs
  LinkedIn*). Agréger à grande échelle des noms, postes et coordonnées de
  personnes physiques, même depuis des profils publics pose aussi un
  problème de protection des données personnelles au regard des régimes
  de protection des données applicables. Ce script génère uniquement un
  lien de recherche LinkedIn à vérifier manuellement, sans extraction
  automatisée.
- **Usage prévu** : prospection B2B raisonnable, à échelle humaine. Cet
  outil n'est pas conçu pour de l'extraction massive et systématique de
  données personnelles à des fins de démarchage non sollicité. Selon
  votre juridiction, la collecte et l'utilisation de données de contact à
  des fins commerciales peuvent être soumises à des obligations légales
  (RGPD ou équivalent local) : vérifiez votre conformité avant tout usage
  commercial.

## Dépannage

**`ModuleNotFoundError` après installation** : vérifiez que l'environnement
virtuel est bien activé (`(venv)` visible dans le prompt) avant
`pip install`.

**Erreurs `numpy`/`pandas` incompatibles** : réinstallez proprement dans
l'environnement virtuel :
```bash
pip uninstall -y numpy pandas pyarrow
pip install --no-cache-dir pandas
```

**`playwright install` échoue (`ECONNRESET`, `ENOTFOUND`)** : problème de
connexion réseau pendant le téléchargement du navigateur (~180 Mo).
Réessayez sur une connexion plus stable, ou ignorez cette étape : le
script fonctionne sans Playwright avec une couverture réduite.

**Overpass ne renvoie aucune entreprise** : la zone est probablement peu
cartographiée sur OpenStreetMap pour ce type de business. Utilisez le mode
de repli (fichier `.txt` d'URLs).

**Ollama non détecté** : le script bascule automatiquement sur la
détection par règles ; aucune action requise, mais les résultats seront
moins précis. Vérifiez `ollama list` si vous souhaitez l'activer.

## Licence

Ce projet est fourni tel quel, à des fins éducatives

## Auteur
Mezago Wilfried Aymar - 2026