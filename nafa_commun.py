"""Outils partages par les robots NAFA : lecture des donnees, appels Supabase, e-mails a l'administrateur.

Secrets (GitHub > Settings > Secrets and variables > Actions) :
  SUPABASE_URL, SUPABASE_SECRET_KEY, BREVO_API_KEY, EXPEDITEUR_EMAIL, ADMIN_EMAIL
"""
import html
import json
import os
import re
import urllib.parse
import urllib.request

ICI = os.path.dirname(os.path.abspath(__file__))
URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
CLE = os.environ.get("SUPABASE_SECRET_KEY", "")


def donnees():
    h = open(os.path.join(ICI, "brvm_assistant.html"), encoding="utf-8").read()
    m = re.search(r"/\*DATA_DEBUT\*/const DATA = (.*?);/\*DATA_FIN\*/", h, re.S)
    return json.loads(m.group(1)) if m else None


def supabase_actif():
    return bool(URL and CLE)


def api(methode, chemin, corps=None, base="/rest/v1/", entetes_sup=None):
    entetes = {"apikey": CLE, "Content-Type": "application/json"}
    if CLE.startswith("eyJ"):  # ancienne cle service_role (JWT)
        entetes["Authorization"] = "Bearer " + CLE
    entetes.update(entetes_sup or {})
    req = urllib.request.Request(URL + base + chemin, method=methode, headers=entetes,
                                 data=json.dumps(corps).encode() if corps is not None else None)
    with urllib.request.urlopen(req, timeout=60) as r:
        t = r.read().decode()
        return json.loads(t) if t else None


def iso_il_y_a(heures):
    import datetime as dt
    return urllib.parse.quote((dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=heures)).strftime("%Y-%m-%dT%H:%M:%SZ"))


def courriel_admin(sujet, lignes, pied=""):
    """Envoie un e-mail a l'administrateur. Renvoie False (sans erreur) si les secrets manquent."""
    cle, exp, dest = os.environ.get("BREVO_API_KEY"), os.environ.get("EXPEDITEUR_EMAIL"), os.environ.get("ADMIN_EMAIL")
    corps = "".join("<li style='margin:6px 0'>%s</li>" % html.escape(str(l)) for l in lignes)
    contenu = ("<div style='font-family:Arial,sans-serif;max-width:600px'><h2 style='color:#1F2F6E'>%s</h2><ul>%s</ul>%s</div>"
               % (html.escape(sujet), corps, pied))
    if not (cle and exp and dest):
        print("E-mail administrateur non envoye (secrets manquants) :", sujet)
        for l in lignes:
            print("  -", l)
        return False
    req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", method="POST",
                                 headers={"api-key": cle, "Content-Type": "application/json", "accept": "application/json"},
                                 data=json.dumps({"sender": {"name": "NAFA robot", "email": exp},
                                                  "to": [{"email": d.strip()} for d in dest.split(",") if d.strip()],
                                                  "subject": sujet, "htmlContent": contenu}).encode())
    urllib.request.urlopen(req, timeout=60).read()
    return True


if __name__ == "__main__":
    # Usage dans le workflow en cas d'echec : python nafa_commun.py --echec "Mise a jour quotidienne"
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == "--echec":
        lien = os.environ.get("RUN_URL", "")
        courriel_admin("NAFA : échec — " + sys.argv[2],
                       ["Le robot s’est arrêté avant la fin : la version précédente de l’application reste en ligne.",
                        "Ouvrez le journal pour voir l’étape en rouge : " + lien if lien else "Ouvrez l’onglet Actions du dépôt GitHub."])
