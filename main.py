import re
import sys
import json
import time
import logging
import unicodedata
import urllib.parse
from urllib import robotparser

import requests
from bs4 import BeautifulSoup
import pandas as pd
from tqdm import tqdm


# CONFIGURATION GENERALE


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

NOMINATIM_USER_AGENT = "ScraperDecideursB2B-ENSPY-Etudiant/1.0"

DELAI_SITES_ENTREPRISE = 2 # entre requêtes sur des sites tiers (sec)
DELAI_NOMINATIM = 1     # imposé par la politique d'usage Nominatim (sec)
DELAI_OVERPASS = 1     # courtoisie envers l'API Overpass (sec)
TIMEOUT_REQUETE = 6
TIMEOUT_OVERPASS = 30

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",   # ex-kumi.systems
    "https://api.openstreetmap.fr/oapi/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

HEADERS_OVERPASS = {
    **HEADERS,
    "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
}

# Configuration Ollama (LLM local pour l'extraction de décideur)
OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen3:4b"
OLLAMA_TIMEOUT = 45

CHEMINS_PAGES_EQUIPE = [
    "", "/a-propos", "/about", "/about-us", "/equipe", "/team",
    "/direction", "/management", "/qui-sommes-nous", "/contact",
    "/contact-us", "/notre-equipe",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("lead_gen")


# MAPPING INTELLIGENT : TYPE DE BUSINESS -> MOTS-CLES DE DECIDEURS (rôles)


MOTS_CLES_PAR_TYPE = {
    "clinique": ["Directeur", "Directeur Medical", "Medecin Chef", "Promoteur", "Gerant"],
    "hopital": ["Directeur", "Directeur Medical", "Medecin Chef", "Promoteur"],
    "hotel": ["Directeur", "Directeur General", "Proprietaire", "General Manager"],
    "auberge": ["Proprietaire", "Gerant"],
    "ecole": ["Directeur", "Fondateur", "Promoteur", "Proviseur"],
    "college": ["Directeur", "Fondateur", "Promoteur", "Proviseur"],
    "universite": ["Recteur", "Directeur", "Fondateur"],
    "restaurant": ["Proprietaire", "Gerant", "Manager", "Directeur"],
    "bar": ["Proprietaire", "Gerant"],
    "cabinet d'avocat": ["Associe", "Avocat Associe", "Directeur", "Fondateur"],
    "avocat": ["Associe", "Avocat Associe", "Directeur", "Fondateur"],
    "cabinet comptable": ["Associe", "Expert Comptable", "Directeur", "Fondateur"],
    "pharmacie": ["Pharmacien Titulaire", "Gerant", "Proprietaire"],
    "banque": ["Directeur General", "Directeur d'Agence"],
    "assurance": ["Directeur General", "Directeur d'Agence"],
    "agence immobiliere": ["Directeur", "Gerant", "Proprietaire"],
    "salon de coiffure": ["Proprietaire", "Gerant"],
    "garage": ["Proprietaire", "Gerant", "Chef d'Atelier"],
    "supermarche": ["Directeur", "Gerant", "Proprietaire"],
    "usine": ["Directeur General", "Directeur d'Usine", "Promoteur"],
    "startup": ["Fondateur", "CEO", "Co-Fondateur"],
    "ong": ["Directeur", "President", "Fondateur"],
}

MOTS_CLES_GENERIQUES = [
    "Directeur General", "Directeur", "Fondateur", "Proprietaire",
    "Promoteur", "Gerant", "CEO", "Manager", "Responsable", "President", "Chef"
]


def obtenir_mots_cles_decideurs(target_business: str, roles_to_find: list) -> list:
    """Construit la liste finale de rôles à rechercher (priorité à
    ROLES_TO_FIND, complétée par le mapping métier, puis le générique)."""
    mots_cles = [r.strip() for r in roles_to_find if r and r.strip()]

    business_normalise = target_business.strip().lower()
    mots_cles_business = []
    for cle, valeurs in MOTS_CLES_PAR_TYPE.items():
        if cle in business_normalise or business_normalise in cle:
            mots_cles_business = valeurs
            break

    if not mots_cles_business:
        mots_cles_business = MOTS_CLES_GENERIQUES

    for mc in mots_cles_business:
        if mc.lower() not in [m.lower() for m in mots_cles]:
            mots_cles.append(mc)

    return mots_cles


# MAPPING INTELLIGENT : TYPE DE BUSINESS -> TAGS OPENSTREETMAP


OSM_TAGS_PAR_TYPE = {
    "clinique": [("amenity", "clinic"), ("amenity", "hospital"), ("healthcare", "clinic")],
    "hopital": [("amenity", "hospital"), ("healthcare", "hospital")],
    "hotel": [("tourism", "hotel"), ("tourism", "guest_house")],
    "auberge": [("tourism", "guest_house"), ("tourism", "hostel")],
    "ecole": [("amenity", "school")],
    "college": [("amenity", "school"), ("amenity", "college")],
    "universite": [("amenity", "university")],
    "restaurant": [("amenity", "restaurant")],
    "bar": [("amenity", "bar"), ("amenity", "pub")],
    "cabinet d'avocat": [("office", "lawyer")],
    "avocat": [("office", "lawyer")],
    "cabinet comptable": [("office", "accountant")],
    "pharmacie": [("amenity", "pharmacy")],
    "banque": [("amenity", "bank")],
    "assurance": [("office", "insurance")],
    "agence immobiliere": [("office", "estate_agent")],
    "salon de coiffure": [("shop", "hairdresser")],
    "garage": [("shop", "car_repair")],
    "supermarche": [("shop", "supermarket")],
    "usine": [("man_made", "works")],
    "ong": [("office", "ngo")],
}


def obtenir_tags_osm(target_business: str) -> list:
    """
    Retourne la liste de tags OSM (clé, valeur) correspondant au type de
    business demandé. Si aucun mapping connu ne matche, on renvoie une
    liste vide : le script bascule alors sur une recherche par nom
    générique (name~target_business).
    """
    business_normalise = target_business.strip().lower()
    for cle, tags in OSM_TAGS_PAR_TYPE.items():
        if cle in business_normalise or business_normalise in cle:
            return tags
    return []


# GEOCODAGE (Nominatim) + RECHERCHE D'ENTREPRISES (Overpass)


def geocoder_localisation(location: str) -> tuple:
    """
    Convertit un nom de ville/pays en bounding box (south, north, west, east)
    via l'API Nominatim (OpenStreetMap), utilisable ensuite par Overpass.
    Retourne None en cas d'échec.
    """
    parametres = {"q": location, "format": "json", "limit": 1}
    headers_nominatim = {"User-Agent": NOMINATIM_USER_AGENT}

    try:
        time.sleep(DELAI_NOMINATIM)
        reponse = requests.get(
            NOMINATIM_URL, params=parametres, headers=headers_nominatim,
            timeout=TIMEOUT_REQUETE,
        )
        reponse.raise_for_status()
        data = reponse.json()
    except (requests.RequestException, ValueError) as e:
        logger.error(f"Erreur de géocodage Nominatim pour '{location}' : {e}")
        return None

    if not data:
        logger.error(f"Aucune zone géographique trouvée pour '{location}'.")
        return None

    bbox = data[0].get("boundingbox")  # [south, north, west, east] en str
    if not bbox or len(bbox) != 4:
        return None

    south, north, west, east = (float(v) for v in bbox)
    return (south, north, west, east)


def _construire_requete_overpass(tags: list, bbox: tuple, nom_recherche: str = None) -> str:
    """Construit la requête Overpass QL pour les tags et la zone donnés."""
    south, north, west, east = bbox
    bbox_str = f"{south},{west},{north},{east}"

    clauses = []
    if tags:
        for cle, valeur in tags:
            clauses.append(f'node["{cle}"="{valeur}"]({bbox_str});')
            clauses.append(f'way["{cle}"="{valeur}"]({bbox_str});')
    else:
        nom_echape = (nom_recherche or "").replace('"', '')
        clauses.append(f'node["name"~"{nom_echape}",i]({bbox_str});')
        clauses.append(f'way["name"~"{nom_echape}",i]({bbox_str});')

    requete = f"[out:json][timeout:{TIMEOUT_OVERPASS}];\n(\n"
    requete += "\n".join(clauses)
    requete += "\n);\nout center tags;"
    return requete


def search_companies(target_business: str, location: str, nombre_max: int = 30) -> list:
    """
    Recherche les entreprises correspondant à TARGET_BUSINESS et LOCATION
    via Overpass API (OpenStreetMap). Retourne une liste de dicts :
    {"nom": str, "url": str|None, "adresse": str, "telephone_osm": str}

    Si Overpass ne renvoie rien (zone non trouvée, aucune entreprise
    référencée, erreur réseau), on bascule sur le mode de repli : une
    liste d'URLs fournie manuellement dans un fichier texte.
    """
    bbox = geocoder_localisation(location)
    if bbox is None:
        logger.warning("Géocodage impossible, bascule sur le mode manuel.")
        return _rechercher_via_fichier_manuel()

    tags = obtenir_tags_osm(target_business)
    requete_overpass = _construire_requete_overpass(tags, bbox, nom_recherche=target_business)

    logger.info(f"Requête Overpass pour '{target_business}' à '{location}'...")

    data = None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            time.sleep(DELAI_OVERPASS)
            reponse = requests.post(
                endpoint, data={"data": requete_overpass},
                headers=HEADERS_OVERPASS, timeout=TIMEOUT_OVERPASS,
            )
            reponse.raise_for_status()
            data = reponse.json()
            logger.info(f"Réponse obtenue via le miroir : {endpoint}")
            break
        except (requests.RequestException, ValueError) as e:
            logger.warning(f"Échec sur {endpoint} : {e}. Tentative du miroir suivant...")
            continue

    if data is None:
        logger.error("Tous les miroirs Overpass ont échoué.")
        logger.warning("Bascule sur le mode manuel suite à l'échec d'Overpass.")
        return _rechercher_via_fichier_manuel()

    elements = data.get("elements", [])
    if not elements:
        logger.warning(
            "Overpass n'a retourné aucune entreprise pour cette recherche "
            "(zone peu cartographiée sur OpenStreetMap, ou type de business "
            "trop spécifique). Bascule sur le mode manuel."
        )
        return _rechercher_via_fichier_manuel()

    resultats = []
    for element in elements[:nombre_max]:
        tags_element = element.get("tags", {})
        nom = tags_element.get("name")
        if not nom:
            continue  # entreprise sans nom renseigné sur OSM, ignorée

        url = (
            tags_element.get("website")
            or tags_element.get("contact:website")
            or tags_element.get("url")
        )

        morceaux_adresse = [
            tags_element.get("addr:street"),
            tags_element.get("addr:housenumber"),
            tags_element.get("addr:city") or location,
        ]
        adresse = " ".join(m for m in morceaux_adresse if m)

        telephone_osm = tags_element.get("contact:phone") or tags_element.get("phone", "")
        email_osm = tags_element.get("contact:email") or tags_element.get("email", "")

        resultats.append({
            "nom": nom,
            "url": url,
            "adresse": adresse,
            "telephone_osm": telephone_osm,
            "email_osm": email_osm,
        })

    logger.info(f"{len(resultats)} entreprise(s) trouvée(s) via OpenStreetMap.")

    if not resultats:
        logger.warning("Aucune entreprise nommée trouvée. Bascule sur le mode manuel.")
        return _rechercher_via_fichier_manuel()

    return resultats


def _rechercher_via_fichier_manuel() -> list:
    """Repli : demande un fichier .txt contenant une URL par ligne."""
    chemin = input(
        "Entrez le chemin d'un fichier .txt contenant une URL d'entreprise "
        "par ligne (ou laissez vide pour annuler) : "
    ).strip()

    if not chemin:
        return []

    try:
        with open(chemin, "r", encoding="utf-8") as f:
            lignes = [l.strip() for l in f if l.strip()]
    except OSError as e:
        logger.error(f"Impossible de lire le fichier '{chemin}' : {e}")
        return []

    return [{"nom": None, "url": url, "adresse": "", "telephone_osm": "", "email_osm": ""} for url in lignes]


# ROBOTS.TXT ET REQUETES HTTP SECURISEES (sites d'entreprise uniquement)


def autorise_par_robots(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        rp = robotparser.RobotFileParser()
        rp.set_url(base + "/robots.txt")
        rp.read()
        return rp.can_fetch(USER_AGENT, url)
    except Exception:
        return True


def requete_get_securisee(url: str):
    if not autorise_par_robots(url):
        logger.info(f"robots.txt interdit le scraping de : {url}")
        return None
    try:
        time.sleep(DELAI_SITES_ENTREPRISE)
        reponse = requests.get(url, headers=HEADERS, timeout=TIMEOUT_REQUETE)
        if reponse.status_code == 200:
            return reponse
        logger.warning(f"Code HTTP {reponse.status_code} pour {url}")
        return None
    except requests.RequestException as e:
        logger.warning(f"Erreur réseau sur {url} : {e}")
        return None


def rendre_page_playwright(url: str) -> str:
    """
    Repli pour les sites dont le contenu est généré en JavaScript. Utilise
    un navigateur headless Chromium via Playwright. Importé localement pour
    que le reste du script fonctionne même si Playwright n'est pas installé.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning(
            "Playwright n'est pas installé. Installez-le avec : "
            "pip install playwright && playwright install chromium"
        )
        return ""

    try:
        with sync_playwright() as p:
            navigateur = p.chromium.launch(headless=True)
            page = navigateur.new_page(user_agent=USER_AGENT)
            page.goto(url, timeout=TIMEOUT_REQUETE * 1000, wait_until="networkidle")
            contenu_html = page.content()
            navigateur.close()
            return contenu_html
    except Exception as e:
        logger.warning(f"Échec du rendu Playwright pour {url} : {e}")
        return ""


def contenu_semble_insuffisant(soup: BeautifulSoup) -> bool:
    """Heuristique : texte visible trop court, signe probable d'un site
    à rendu JavaScript non capturé par le HTML statique."""
    texte = soup.get_text(strip=True)
    return len(texte) < 200


# EXTRACTION DU DECIDEUR — LLM local (Ollama/Qwen3) avec repli regex


PATTERN_NOM_PROPRE = re.compile(
    r"\b([A-ZÀ-Ý][A-ZÀ-Ýa-zà-ÿ'\-]+(?:\s+[A-ZÀ-Ý][A-ZÀ-Ýa-zà-ÿ'\-]+){1,3})\b"
)
PATTERN_EMAIL = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
PATTERN_TELEPHONE = re.compile(r"(\+?\d{1,4}[\s.\-]?)?(\(?\d{2,4}\)?[\s.\-]?){2,5}\d{2,4}")

MOTS_EXCLUS_DES_NOMS = {
    "le", "la", "les", "un", "une", "des", "du", "de", "mot", "message",
    "note", "notre", "nos", "bienvenue", "bienvenu", "accueil", "cliquez",
    "contactez", "decouvrez", "découvrez", "merci", "suivez", "actualite",
    "actualité", "actualites", "actualités", "presentation", "présentation",
}
TITRES_CIVILITE = {"dr", "pr", "pr.", "dr.", "mme", "mr", "m", "m.", "prof", "prof."}


def _est_nom_plausible(candidat: str) -> bool:
    mots = normaliser_accents(candidat).split()
    return not any(mot in MOTS_EXCLUS_DES_NOMS for mot in mots)


def _nettoyer_titre_civilite(nom: str) -> str:
    mots = nom.split()
    while mots and mots[0].lower().rstrip(".") in TITRES_CIVILITE:
        mots.pop(0)
    return " ".join(mots) if mots else nom


def normaliser_accents(texte: str) -> str:
    """
    Retire les accents et met en minuscule, pour comparer des mots-clés
    saisis sans accent (ex: "Gerant") avec du texte réel qui en contient
    presque toujours (ex: "Gérant").
    """
    forme_decomposee = unicodedata.normalize("NFKD", texte)
    sans_accents = "".join(c for c in forme_decomposee if not unicodedata.combining(c))
    return sans_accents.lower()


def find_decision_maker_regex(soup: BeautifulSoup, roles_list: list) -> list:
    """Repli par règles (regex) si Ollama est indisponible."""
    trouves = []
    texte_brut = soup.get_text(separator="\n")
    lignes = [l.strip() for l in texte_brut.split("\n") if l.strip()]

    for role in roles_list:
        role_normalise = normaliser_accents(role)
        mots_role_normalises = set(role_normalise.split())

        for i, ligne in enumerate(lignes):
            if role_normalise not in normaliser_accents(ligne):
                continue

            lignes_candidates = []
            if i - 1 >= 0:
                lignes_candidates.append(lignes[i - 1])
            if i + 1 < len(lignes):
                lignes_candidates.append(lignes[i + 1])
            mots_ligne = ligne.split()
            ligne_sans_role = " ".join(
                m for m in mots_ligne if normaliser_accents(m) not in mots_role_normalises
            )
            lignes_candidates.append(ligne_sans_role)

            nom_trouve = None
            for candidate in lignes_candidates:
                match = PATTERN_NOM_PROPRE.search(candidate)
                if match:
                    candidat_nom = _nettoyer_titre_civilite(match.group(1).strip())
                    if (role_normalise not in normaliser_accents(candidat_nom)
                            and _est_nom_plausible(candidat_nom)):
                        nom_trouve = candidat_nom
                        break

            if nom_trouve:
                trouves.append({"nom": nom_trouve, "poste": role})
                break
        if len(trouves) >= len(roles_list):
            break

    return trouves


def _appeler_ollama(prompt: str) -> str:
    """Envoie un prompt au modèle Qwen3 4B via l'API locale Ollama.
    Retourne la réponse texte brute, ou "" en cas d'échec."""
    try:
        reponse = requests.post(
            OLLAMA_URL,
            json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
            timeout=OLLAMA_TIMEOUT,
        )
        reponse.raise_for_status()
        return reponse.json().get("response", "")
    except requests.RequestException as e:
        logger.warning(f"Ollama indisponible ({e}). Repli sur la détection par règles.")
        return ""


def find_decision_maker_llm(soup: BeautifulSoup, roles_list: list, target_business: str) -> list:
    """
    Utilise le LLM local (Qwen3 4B via Ollama) pour extraire le nom et le
    poste du/des décideur(s), à partir du texte de la page. Bascule
    automatiquement sur `find_decision_maker_regex` si Ollama n'est pas
    joignable ou renvoie une sortie inexploitable.
    """
    texte_page = soup.get_text(separator=" ", strip=True)
    texte_page = texte_page[:4000]  # contexte raisonnable pour un modèle 4B

    roles_str = ", ".join(roles_list)
    prompt = f"""Tu analyses le texte d'une page web d'une entreprise de type "{target_business}".
Trouve le nom complet et le poste de la ou des personnes qui occupent l'un
de ces rôles, par ordre de priorité : {roles_str}.

Réponds UNIQUEMENT avec un tableau JSON valide, sans aucun texte autour,
au format exact :
[{{"nom": "Nom Prenom", "poste": "role trouve"}}]

Si aucun décideur correspondant n'est mentionné dans le texte, réponds
avec un tableau vide : []

Texte de la page :
\"\"\"{texte_page}\"\"\""""

    reponse_brute = _appeler_ollama(prompt)
    if not reponse_brute:
        return find_decision_maker_regex(soup, roles_list)

    match_json = re.search(r"\[.*\]", reponse_brute, re.DOTALL)
    if not match_json:
        logger.warning("Réponse Ollama non exploitable, repli sur les règles.")
        return find_decision_maker_regex(soup, roles_list)

    try:
        resultats = json.loads(match_json.group(0))
    except json.JSONDecodeError:
        logger.warning("JSON invalide renvoyé par Ollama, repli sur les règles.")
        return find_decision_maker_regex(soup, roles_list)

    resultats_valides = [
        r for r in resultats
        if isinstance(r, dict) and r.get("nom") and r.get("poste")
    ]
    return resultats_valides


def construire_lien_recherche_linkedin(nom_entreprise: str, nom_personne: str = "") -> str:
    """Génère un lien de recherche LinkedIn ."""
    terme = f"{nom_personne} {nom_entreprise}".strip()
    terme_encode = urllib.parse.quote(terme)
    return f"https://www.linkedin.com/search/results/all/?keywords={terme_encode}"


# EXTRACTION DES DONNEES D'UNE ENTREPRISE


TITRES_GENERIQUES_A_REJETER = {
    "accueil", "home", "bienvenue", "welcome", "index", "page d'accueil",
    "homepage", "bienvenu",
}


def _extraire_nom_entreprise(soup: BeautifulSoup) -> str:
    meta_site_name = soup.find("meta", property="og:site_name")
    if meta_site_name and meta_site_name.get("content"):
        return meta_site_name["content"].strip()

    if soup.title and soup.title.string:
        titre = soup.title.string.strip().split("|")[0].split("-")[0].strip()
        if titre.lower() not in TITRES_GENERIQUES_A_REJETER and len(titre) > 2:
            return titre

    h1 = soup.find("h1")
    if h1 and h1.get_text(strip=True):
        texte_h1 = h1.get_text(strip=True)
        if texte_h1.lower() not in TITRES_GENERIQUES_A_REJETER:
            return texte_h1

    return None


def extract_company_data(entreprise: dict, roles_to_find: list, target_business: str) -> dict:
    """
    Complète les données d'une entreprise déjà trouvée via Overpass (ou la
    liste manuelle) : scrape son site officiel s'il existe, pour en
    extraire email, téléphone (si pas déjà connu via OSM) et décideur(s).
    """
    url = entreprise.get("url")

    donnees = {
        "Nom_Entreprise": entreprise.get("nom"),
        "Type_Business": target_business,
        "Adresse": entreprise.get("adresse", ""),
        "Telephone_Entreprise": entreprise.get("telephone_osm", ""),
        "Email_Entreprise": entreprise.get("email_osm", ""),
        "Site_Web": url or "",
        "DecisionMaker1_Nom_Prenom": "",
        "DecisionMaker1_Poste": "",
        "DecisionMaker1_LinkedIn": "",
        "DecisionMaker1_Telephone": "",
        "DecisionMaker2_Nom_Prenom": "",
        "DecisionMaker2_Poste": "",
        "DecisionMaker2_LinkedIn": "",
        "DecisionMaker2_Telephone": "",
        "Source_URL": url or "OpenStreetMap",
    }

    if not url:
        return donnees

    parsed = urllib.parse.urlparse(url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"

    decideurs_trouves = []
    emails_trouves = set()
    telephones_trouves = set()

    for index_chemin, chemin in enumerate(CHEMINS_PAGES_EQUIPE):
        page_url = base_url + chemin
        reponse = requete_get_securisee(page_url)

        if reponse is None:
            if index_chemin == 0:
                logger.warning(f"Site injoignable, abandon : {base_url}")
                break
            continue

        soup = BeautifulSoup(reponse.text, "html.parser")

        if contenu_semble_insuffisant(soup):
            html_rendu = rendre_page_playwright(page_url)
            if html_rendu:
                soup = BeautifulSoup(html_rendu, "html.parser")

        if not donnees["Nom_Entreprise"]:
            nom_detecte = _extraire_nom_entreprise(soup)
            if nom_detecte:
                donnees["Nom_Entreprise"] = nom_detecte

        texte = soup.get_text(separator=" ")

        for email in PATTERN_EMAIL.findall(texte):
            emails_trouves.add(email.lower())

        for tel_match in PATTERN_TELEPHONE.findall(texte):
            tel_complet = "".join(tel_match) if isinstance(tel_match, tuple) else tel_match
            tel_nettoye = re.sub(r"[^\d+]", "", tel_complet)
            if len(tel_nettoye) >= 8:
                telephones_trouves.add(tel_nettoye)

        nouveaux_decideurs = find_decision_maker_llm(soup, roles_to_find, target_business)
        for d in nouveaux_decideurs:
            if d["poste"] not in [dd["poste"] for dd in decideurs_trouves]:
                decideurs_trouves.append(d)

        if len(decideurs_trouves) >= 2:
            break

    if not donnees["Nom_Entreprise"]:
        donnees["Nom_Entreprise"] = parsed.netloc.replace("www.", "")

    if not donnees["Email_Entreprise"]:
        donnees["Email_Entreprise"] = next(iter(emails_trouves), "")
    if not donnees["Telephone_Entreprise"]:
        donnees["Telephone_Entreprise"] = next(iter(telephones_trouves), "")

    for index, cle_dm in enumerate(["DecisionMaker1", "DecisionMaker2"]):
        if index < len(decideurs_trouves):
            d = decideurs_trouves[index]
            donnees[f"{cle_dm}_Nom_Prenom"] = d["nom"]
            donnees[f"{cle_dm}_Poste"] = d["poste"]
            donnees[f"{cle_dm}_LinkedIn"] = construire_lien_recherche_linkedin(
                donnees["Nom_Entreprise"], d["nom"]
            )
            donnees[f"{cle_dm}_Telephone"] = ""

    return donnees


# EXPORT EXCEL


COLONNES_FINALES = [
    "Nom_Entreprise", "Type_Business", "Adresse", "Telephone_Entreprise",
    "Email_Entreprise", "Site_Web",
    "DecisionMaker1_Nom_Prenom", "DecisionMaker1_Poste",
    "DecisionMaker1_LinkedIn", "DecisionMaker1_Telephone",
    "DecisionMaker2_Nom_Prenom", "DecisionMaker2_Poste",
    "DecisionMaker2_LinkedIn", "DecisionMaker2_Telephone",
    "Source_URL",
]


def export_to_excel(df: pd.DataFrame, filename: str) -> None:
    for colonne in COLONNES_FINALES:
        if colonne not in df.columns:
            df[colonne] = ""
    df = df[COLONNES_FINALES]

    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Leads")
        feuille = writer.sheets["Leads"]
        for i, colonne in enumerate(df.columns, start=1):
            largeur = max(15, min(40, df[colonne].astype(str).map(len).max() + 2))
            feuille.column_dimensions[feuille.cell(row=1, column=i).column_letter].width = largeur

    logger.info(f"Fichier Excel exporté : {filename}")


# PROGRAMME PRINCIPAL


def demander_parametres():
    print(" SCRAPER GENERIQUE DE DECIDEURS B2B (Overpass + Playwright + Ollama)")
    print("\n")

    target_business = input("1. Type de business (ex: clinique, hotel, restaurant) : ").strip()
    location = input("2. Ville ou Pays (ex: Bafoussam, Paris, Cameroun) : ").strip()

    print("3. Rôles à rechercher, par ordre de priorité (2 rôles).")
    role1 = input("   Rôle prioritaire (ex: Proprietaire) : ").strip()
    role2 = input("   Rôle secondaire (ex: Gerant) : ").strip()
    roles_to_find = [r for r in [role1, role2] if r]

    return target_business, location, roles_to_find


def main():
    target_business, location, roles_to_find = demander_parametres()

    mots_cles_decideurs = obtenir_mots_cles_decideurs(target_business, roles_to_find)
    logger.info(f"Mots-clés de décideurs utilisés : {mots_cles_decideurs}")

    entreprises_candidates = search_companies(target_business, location)

    if not entreprises_candidates:
        logger.warning("Aucune entreprise trouvée. Le script s'arrête ici.")
        return

    lignes_resultat = []

    for entreprise in tqdm(entreprises_candidates, desc="Extraction des entreprises"):
        try:
            donnees = extract_company_data(entreprise, mots_cles_decideurs, target_business)
            lignes_resultat.append(donnees)
        except Exception as e:
            logger.error(f"Erreur sur {entreprise.get('url') or entreprise.get('nom')} : {e}")
            continue

    if not lignes_resultat:
        logger.warning("Aucune donnée exploitable n'a été extraite.")
        return

    df = pd.DataFrame(lignes_resultat)
    df = df.drop_duplicates(subset=["Nom_Entreprise", "Adresse"], keep="first")

    nom_fichier = f"leads_{target_business}_{location}.xlsx".replace(" ", "_").lower()
    export_to_excel(df, nom_fichier)

    print(f"\nTerminé. {len(df)} entreprise(s) exportée(s) dans '{nom_fichier}'.")


if __name__ == "__main__":
    main()
