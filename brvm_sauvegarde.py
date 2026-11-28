"""Sauvegarde chiffree de la base NAFA (Supabase) et restauration.

  python brvm_sauvegarde.py exporter            -> sauvegarde_AAAAMMJJ.nafa (chiffre)
  python brvm_sauvegarde.py verifier FICHIER    -> dechiffre et affiche le contenu (sans rien ecrire)
  python brvm_sauvegarde.py restaurer FICHIER   -> remet les donnees dans la base indiquee par SUPABASE_URL
                                                   (a faire de preference dans un projet Supabase vide)
Secrets : SUPABASE_URL, SUPABASE_SECRET_KEY, SAUVEGARDE_MOT_DE_PASSE (au moins 16 caracteres, a garder hors de GitHub aussi).
Les pieces justificatives (stockage de fichiers) ne sont pas sauvegardees : elles doivent etre supprimees
apres transmission a la SGI.
"""
import datetime as dt
import gzip
import json
import os
import subprocess
import sys
import tempfile

import nafa_commun as C

# Ordre de restauration : les tables dont d'autres dependent d'abord
TABLES = ["sgi", "profils", "preferences", "agents_sgi", "lignes", "favoris", "alertes", "dossiers",
          "dossiers_historique", "alertes_envoyees", "evenements", "erreurs"]
# Colonnes "id" numerotees automatiquement : on ne les reecrit pas a la restauration
ID_AUTO = {"lignes", "alertes", "dossiers_historique", "alertes_envoyees", "evenements", "erreurs"}
COLONNES_UTILISATEUR = {"profils": "id", "preferences": "user_id", "agents_sgi": "user_id", "lignes": "user_id",
                        "favoris": "user_id", "alertes": "user_id", "dossiers": "user_id"}
CONFLIT = {"sgi": "id", "profils": "id", "preferences": "user_id", "agents_sgi": "user_id", "favoris": "user_id,ticker",
           "lignes": "user_id,ticker", "dossiers": "id"}


def mot_de_passe():
    m = os.environ.get("SAUVEGARDE_MOT_DE_PASSE", "")
    if len(m) < 16:
        sys.exit("SAUVEGARDE_MOT_DE_PASSE manquant ou trop court (16 caracteres minimum).")
    return m


def openssl(args, entree, sortie):
    r = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt"] + args +
                       ["-pass", "env:SAUVEGARDE_MOT_DE_PASSE", "-in", entree, "-out", sortie], capture_output=True, text=True)
    if r.returncode:
        sys.exit("Chiffrement impossible : " + (r.stderr.strip() or "mot de passe incorrect ?"))


def lire_table(nom, api=None):
    api = api or C.api
    lignes, debut = [], 0
    while True:
        lot = api("GET", "%s?select=*&limit=1000&offset=%d" % (nom, debut)) or []
        lignes += lot
        if len(lot) < 1000:
            return lignes
        debut += 1000


def lire_utilisateurs(api=None):
    api = api or C.api
    out, page = [], 1
    while True:
        r = api("GET", "admin/users?per_page=1000&page=%d" % page, base="/auth/v1/")
        lot = r.get("users", []) if isinstance(r, dict) else (r or [])
        out += [{"id": u["id"], "email": u.get("email"), "phone": u.get("phone"), "created_at": u.get("created_at")} for u in lot]
        if len(lot) < 1000:
            return out
        page += 1


def exporter(api=None, dossier="."):
    mot_de_passe()
    contenu = {"date": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "tables": {}, "erreurs": []}
    for t in TABLES:
        try:
            contenu["tables"][t] = lire_table(t, api)
        except Exception as ex:
            contenu["erreurs"].append("%s : %s" % (t, str(ex)[:120]))
    try:
        contenu["utilisateurs"] = lire_utilisateurs(api)
    except Exception as ex:
        contenu["erreurs"].append("utilisateurs : %s" % str(ex)[:120])
    if not contenu["tables"]:
        sys.exit("Aucune table lue : sauvegarde annulee. " + " | ".join(contenu["erreurs"]))
    nom = os.path.join(dossier, "sauvegarde_%s.nafa" % dt.date.today().strftime("%Y%m%d"))
    with tempfile.NamedTemporaryFile(suffix=".json.gz", delete=False) as f:
        f.write(gzip.compress(json.dumps(contenu, ensure_ascii=False).encode()))
    openssl([], f.name, nom)
    os.remove(f.name)
    resume = ", ".join("%s %d" % (t, len(v)) for t, v in contenu["tables"].items())
    print("Sauvegarde %s : %s ; %d utilisateurs%s" % (nom, resume, len(contenu.get("utilisateurs", [])),
                                                     (" ; erreurs : " + " | ".join(contenu["erreurs"])) if contenu["erreurs"] else ""))
    return nom


def ouvrir(fichier):
    mot_de_passe()
    with tempfile.NamedTemporaryFile(suffix=".json.gz", delete=False) as f:
        pass
    openssl(["-d"], fichier, f.name)
    contenu = json.loads(gzip.decompress(open(f.name, "rb").read()))
    os.remove(f.name)
    return contenu


def verifier(fichier):
    c = ouvrir(fichier)
    print("Sauvegarde du %s" % c["date"])
    for t, v in c["tables"].items():
        print("  %-22s %6d lignes" % (t, len(v)))
    print("  %-22s %6d" % ("utilisateurs", len(c.get("utilisateurs", []))))
    if c.get("erreurs"):
        print("  Tables non sauvegardees : " + " | ".join(c["erreurs"]))
    return c


def restaurer(fichier, api=None):
    api = api or C.api
    c = ouvrir(fichier)
    # 1. Comptes : on recree chaque utilisateur ; s'il recoit un nouvel identifiant, ses lignes suivent
    corresp = {}
    for u in c.get("utilisateurs", []):
        if not u.get("email"):
            continue
        try:
            r = api("POST", "admin/users", {"id": u["id"], "email": u["email"], "email_confirm": True}, base="/auth/v1/")
            corresp[u["id"]] = (r or {}).get("id", u["id"])
        except Exception:
            existants = {x["email"]: x["id"] for x in lire_utilisateurs(api)}
            if u["email"] in existants:
                corresp[u["id"]] = existants[u["email"]]
    # 2. Tables, dans l'ordre des dependances
    for t in TABLES:
        lignes = c["tables"].get(t, [])
        if not lignes:
            continue
        col = COLONNES_UTILISATEUR.get(t)
        prep = []
        for l in lignes:
            l = dict(l)
            if t in ID_AUTO:
                l.pop("id", None)
            if col and l.get(col) in corresp:
                l[col] = corresp[l[col]]
            prep.append(l)
        if t == "alertes_envoyees":
            continue  # depend des numeros d'alertes, qui changent : une alerte pourra etre renvoyee une fois
        entetes = {"Prefer": "resolution=merge-duplicates,return=minimal"}
        chemin = t + ("?on_conflict=" + CONFLIT[t] if t in CONFLIT else "")
        for i in range(0, len(prep), 500):
            api("POST", chemin, prep[i:i + 500], entetes_sup=entetes)
        print("  %-22s %6d lignes restaurees" % (t, len(prep)))
    print("Restauration terminee. Verifiez quelques comptes dans l'application.")


def purger(api=None):
    """Supprime les statistiques et erreurs de plus de 13 mois (donnees minimisees)."""
    api = api or C.api
    for t in ("evenements", "erreurs"):
        try:
            api("DELETE", "%s?le=lt.%s" % (t, C.iso_il_y_a(24 * 400)))
        except Exception as ex:
            print("Purge %s impossible : %s" % (t, str(ex)[:100]))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["exporter"]:
        if not C.supabase_actif():
            sys.exit("SUPABASE_URL et SUPABASE_SECRET_KEY sont necessaires.")
        exporter()
        purger()
    elif a[:1] == ["verifier"] and len(a) == 2:
        verifier(a[1])
    elif a[:1] == ["restaurer"] and len(a) == 2:
        if not C.supabase_actif():
            sys.exit("SUPABASE_URL et SUPABASE_SECRET_KEY du projet cible sont necessaires.")
        restaurer(a[1])
    else:
        print(__doc__)
