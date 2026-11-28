"""Controle de sante de NAFA, lance chaque soir apres la construction de l'application.

  python brvm_sante.py                 controle ; e-mail a l'administrateur s'il y a un probleme ;
                                       code de sortie 2 si l'application est cassee (publication bloquee)
  python brvm_sante.py --hebdo         rapport de la semaine (sante + statistiques d'usage), toujours envoye
  python brvm_sante.py --ne-pas-bloquer  ne bloque jamais (code de sortie 0)
Resultat ecrit dans sante.json.
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys

import nafa_commun as C

CRITIQUE, AVERT = "critique", "avertissement"


def jours_ouvres_depuis(date_fr):
    j, m, a = (int(x) for x in date_fr.split("/"))
    d, auj, n = dt.date(a, m, j), dt.date.today(), 0
    while d < auj:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def controler():
    pb = []
    d = C.donnees()
    if not d:
        return [(CRITIQUE, "Les données de l’application sont illisibles (bloc DATA introuvable).")], {}
    # 1. Le code de l'application se lit-il ?
    page = os.path.join(C.ICI, "site", "index.html")
    if os.path.exists(page) and shutil.which("node"):
        h = open(page, encoding="utf-8").read()
        for i, s in enumerate(re.findall(r"<script>(.*?)</script>", h, re.S)):
            tmp = os.path.join(C.ICI, ".controle_%d.js" % i)
            open(tmp, "w", encoding="utf-8").write(s)
            r = subprocess.run(["node", "--check", tmp], capture_output=True, text=True)
            os.remove(tmp)
            if r.returncode:
                msg = next((l for l in r.stderr.splitlines() if "Error" in l), r.stderr.strip()[:200])
                pb.append((CRITIQUE, "Erreur de syntaxe dans le code de l’application : " + msg[:200]))
    elif not os.path.exists(page):
        pb.append((CRITIQUE, "Le dossier site/ n’a pas été construit."))
    # 2. Donnees de marche
    n = len(d.get("stocks", []))
    if n < 40:
        pb.append((CRITIQUE, "Seulement %d sociétés dans l’application (au moins 40 attendues)." % n))
    elif n < 45:
        pb.append((AVERT, "%d sociétés seulement dans l’application." % n))
    try:
        retard = jours_ouvres_depuis(d["maj"])
        if retard > 2:
            pb.append((AVERT, "Les cours datent du %s (%d jours ouvrés de retard) : la source des cours ne répond peut-être plus." % (d["maj"], retard)))
    except Exception:
        pb.append((AVERT, "Date des cours illisible : %s" % d.get("maj")))
    nf = sum(1 for s in d.get("stocks", []) if s.get("fond"))
    if nf < 40:
        pb.append((AVERT, "Fondamentaux disponibles pour %d sociétés seulement." % nf))
    if not (d.get("indices") or {}).get("principaux"):
        pb.append((AVERT, "Indices BRVM absents."))
    act = sorted((a.get("d", "") for a in d.get("actus", [])), reverse=True)
    if not act or act[0] < (dt.date.today() - dt.timedelta(days=7)).isoformat():
        pb.append((AVERT, "Aucune annonce de moins de 7 jours : la collecte des annonces est peut-être en panne."))
    p = os.path.join(C.ICI, "obligations.json")
    if os.path.exists(p):
        o = json.load(open(p, encoding="utf-8"))
        if len(o.get("obligations", [])) < 150:
            pb.append((AVERT, "Seulement %d obligations lues dans le bulletin de la cote." % len(o.get("obligations", []))))
    # 3. Base de donnees en ligne (le simple appel garde aussi le projet Supabase actif)
    info = {"societes": n, "fondamentaux": nf, "cours_du": d.get("maj")}
    if C.supabase_actif():
        try:
            C.api("GET", "sgi?select=id&limit=1")
            err = C.api("GET", "erreurs?select=message,version,vue&le=gte.%s&order=le.desc&limit=50" % C.iso_il_y_a(24)) or []
            info["erreurs_24h"] = len(err)
            if err:
                freq = {}
                for e in err:
                    freq[e["message"]] = freq.get(e["message"], 0) + 1
                top = sorted(freq.items(), key=lambda x: -x[1])[:3]
                pb.append((AVERT, "%d erreur(s) chez les utilisateurs en 24 h, dont : %s" % (len(err), " ; ".join("%s (%d)" % (m[:90], k) for m, k in top))))
        except Exception as ex:
            pb.append((AVERT, "Base de données Supabase injoignable ou incomplète : %s" % str(ex)[:150]))
    return pb, info


def statistiques():
    """Resume d'usage sur 7 jours, lu dans la table evenements."""
    if not C.supabase_actif():
        return []
    try:
        ev = C.api("GET", "evenements?select=appareil,evt,detail&le=gte.%s&limit=50000" % C.iso_il_y_a(24 * 7)) or []
    except Exception as ex:
        return ["Statistiques indisponibles : %s" % str(ex)[:120]]
    app = {e["appareil"] for e in ev}
    compte = lambda evt: len({e["appareil"] for e in ev if e["evt"] == evt})
    vues = {}
    for e in ev:
        if e["evt"] == "vue" and e.get("detail"):
            k = e["detail"].split(":")[0]
            vues[k] = vues.get(k, 0) + 1
    top = ", ".join("%s (%d)" % kv for kv in sorted(vues.items(), key=lambda x: -x[1])[:5])
    return ["Personnes actives sur 7 jours : %d" % len(app),
            "Écrans les plus vus : %s" % (top or "aucun"),
            "Ont ajouté une action au portefeuille : %d · créé une alerte : %d · envoyé un dossier : %d" % (compte("ajout_pf"), compte("alerte"), compte("dossier")),
            "Leçons terminées : %d · partages WhatsApp : %d" % (sum(1 for e in ev if e["evt"] == "lecon_ok"), sum(1 for e in ev if e["evt"] == "partage"))]


def main(args):
    pb, info = controler()
    statut = CRITIQUE if any(n == CRITIQUE for n, _ in pb) else AVERT if pb else "ok"
    json.dump({"date": dt.datetime.now().isoformat(timespec="minutes"), "statut": statut, "problemes": [m for _, m in pb], "infos": info},
              open(os.path.join(C.ICI, "sante.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Santé : %s" % statut)
    for n, m in pb:
        print("  [%s] %s" % (n, m))
    lignes = ["[%s] %s" % (n, m) for n, m in pb]
    if "--hebdo" in args:
        C.courriel_admin("NAFA : rapport de la semaine", (lignes or ["Aucun problème détecté."]) + statistiques())
    elif pb:
        sujet = "NAFA : application NON publiée" if statut == CRITIQUE else "NAFA : point à vérifier"
        C.courriel_admin(sujet, lignes + (["La version précédente reste en ligne."] if statut == CRITIQUE else []))
    if statut == CRITIQUE and "--ne-pas-bloquer" not in args:
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv[1:])
