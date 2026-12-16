import os
import posixpath
import sys
import tarfile
import tempfile

from dat_output_dir import replace_directory
from http_session import retrying_session

# Mirroirs des depots GitHub d'AntoPISA (progetto-SNAPS), copies a
# l'identique sous AntoPISA/<depot>/ :
#   - MAME_SupportFiles : catver.ini, category.ini, languages.ini,
#     bestgames.ini, series.ini, version.ini, command.dat, gameinit.dat,
#     messinfo.dat, renameSET.dat, CHD-Info, mameIDs, whatsnew...
#   - MAME_Dats : dats MAME, MAME (arcade/mess/ROMs), MAMEUI, HBMAME, ARCADE
#     (dat + xml) et listes logicielles (hash/).
# Une seule archive tar.gz par depot (codeload.github.com), plutot qu'un
# fichier a la fois via l'API : ~1600 fichiers, la limite de l'API serait
# vite atteinte.
REPOS = {
    "MAME_SupportFiles": "https://codeload.github.com/AntoPISA/MAME_SupportFiles/tar.gz/refs/heads/main",
    "MAME_Dats": "https://codeload.github.com/AntoPISA/MAME_Dats/tar.gz/refs/heads/main",
}
OUTPUT_ROOT = "AntoPISA"

# Outillage, pas des donnees : programmes et scripts d'AntoPISA (avec leurs
# readme/config), et anciens paquets messinfo qui reprennent messinfo.dat.
EXCLUDED_DIRS = {
    "MAME_SupportFiles": [
        "chdinfo.txt/CHDmanGUI",
        "category.ini/find_machine_with_artworks",
        "messinfo.dat/description_updater",
        "messinfo.dat/messinfo2whatsnew",
        "messinfo.dat/messinfo_news",
        "messinfo.dat/messinfo_updater",
        "messinfo.dat/latest package",
    ],
}
# Filet de securite si un nouvel outil apparait ailleurs en amont.
EXCLUDED_EXTENSIONS = (".exe", ".py")

# GitHub refuse tout fichier versionne de plus de 100 Mo, ce qui ferait
# echouer le push de TOUT le rebuild. arcade.xml fait deja ~92 Mo : au-dela
# de ce seuil le fichier est ecarte (signale dans le journal) plutot que de
# bloquer les autres sources.
MAX_FILE_SIZE = 95 * 1024 * 1024


def _excluded(repo, rel_path):
    if rel_path.lower().endswith(EXCLUDED_EXTENSIONS):
        return True
    return any(rel_path == d or rel_path.startswith(d + "/") for d in EXCLUDED_DIRS.get(repo, []))


def mirror(repo, url, session):
    print(f"\n== {repo}")
    with tempfile.TemporaryFile() as tmp:
        with session.get(url, stream=True, timeout=300) as resp:
            resp.raise_for_status()
            for chunk in resp.iter_content(chunk_size=1 << 20):
                tmp.write(chunk)
        print(f"Archive : {tmp.tell() / 1048576:.0f} Mo")
        tmp.seek(0)

        kept = skipped = too_big = 0
        with replace_directory(os.path.join(OUTPUT_ROOT, repo)) as out_dir, \
                tarfile.open(fileobj=tmp, mode="r:gz") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                # "MAME_Dats-main/MAME_dat/MAME.dat" -> "MAME_dat/MAME.dat"
                parts = member.name.split("/", 1)
                if len(parts) < 2:
                    continue
                rel_path = posixpath.normpath(parts[1])
                if rel_path.startswith(("../", "/")) or rel_path == "..":
                    raise ValueError(f"chemin refuse dans l'archive : {member.name}")
                if _excluded(repo, rel_path):
                    skipped += 1
                    continue
                if member.size > MAX_FILE_SIZE:
                    print(f"::warning::{repo}/{rel_path} ignore : {member.size / 1048576:.0f} Mo, "
                          f"au-dela de la limite GitHub de 100 Mo par fichier")
                    too_big += 1
                    continue

                dest = os.path.join(out_dir, *rel_path.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with tar.extractfile(member) as src, open(dest, "wb") as f:
                    while chunk := src.read(1 << 20):
                        f.write(chunk)
                kept += 1

        print(f"{kept} fichier(s) copie(s), {skipped} outil(s) ecarte(s), {too_big} trop gros")
        if kept == 0:
            raise RuntimeError(f"{repo} : archive vide")


def build():
    session = retrying_session()
    failed = []
    for repo, url in REPOS.items():
        try:
            mirror(repo, url, session)
        except Exception as e:  # un depot en panne n'empeche pas l'autre
            print(f"{repo} : echec ({e}), copie de la veille conservee")
            failed.append(repo)
    if failed:
        sys.exit(f"Non rafraichi(s) : {', '.join(failed)}")
    print("Finished")


if __name__ == "__main__":
    build()
