import os
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile
from time import sleep

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By

from dat_output_dir import replace_directory

regex = {
    "date" : r"[0-9]{8}-[0-9]{6}",
    "name" : r"(.*?.)( \([0-9]{8}-[0-9]{6}\).dat)"
}

no_intro_type = {
    "standard"     : "standard",
    "parent-clone" : "xml"
}

# valeur du bouton radio "dat_type" de la page de telechargement quotidien
DAT_TYPE_VALUE = {
    "standard"     : "dat",
    "parent-clone" : "pc",
}

DATOMATIC = "https://datomatic.no-intro.org/index.php"
DAILY_URL = DATOMATIC + "?page=download&op=daily"

# Datomatic change regulierement la structure de ses pages : des XPath absolus
# (/html/body/div/header/...) ont casse le 2026-10-17 et la source est restee
# figee deux mois sans que le run echoue (continue-on-error). On repere donc
# les elements par leur texte ou leur nom, et en cas d'echec la page est
# affichee dans le journal pour voir directement ce qui a change.


def _lower(expr):
    return f"translate({expr}, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')"


def _button_xpath(*words, scope="//"):
    """Bouton (input submit/button) dont la valeur ou le texte contient un des mots."""
    conds = []
    for w in words:
        conds.append(f"contains({_lower('@value')}, '{w}')")
        conds.append(f"contains({_lower('normalize-space(.)')}, '{w}')")
    cond = " or ".join(conds)
    return (f"{scope}input[(@type='submit' or @type='button') and ({cond})]"
            f" | {scope}button[{cond}]")


def _find(driver, xpaths, what):
    """Premier element visible trouve parmi plusieurs XPath (le plus robuste d'abord)."""
    for xp in xpaths:
        for el in driver.find_elements(By.XPATH, xp):
            if el.is_displayed():
                return el
    raise LookupError(f"element introuvable : {what}")


def _accept_terms_if_asked(driver):
    """Datomatic peut afficher une page de conditions d'utilisation a valider."""
    driver.implicitly_wait(0)
    try:
        for xp in (_button_xpath("accept", "agree", "i understand", "continue", "enter"),
                   "/html/body/div/form/input[2]"):
            buttons = [b for b in driver.find_elements(By.XPATH, xp) if b.is_displayed()]
            if buttons and not driver.find_elements(By.XPATH, "//input[@name='dat_type']"):
                print("Accepting datomatic terms ...")
                buttons[0].click()
                sleep(2)
                return
    finally:
        driver.implicitly_wait(10)


def _dump_page(driver, label):
    try:
        print(f"\n----- datomatic page ({label}) : {driver.current_url} -----")
        print(driver.page_source[:20000])
        print("----- end of page -----\n")
        driver.save_screenshot(f"no-intro-{label}.png")
    except WebDriverException as e:
        print(f"(page dump failed: {e})")


def _download_pack(key, dir_path):
    options = webdriver.FirefoxOptions()
    options.set_preference("browser.download.folderList", 2)
    options.set_preference("browser.download.manager.showWhenStarting", False)
    options.set_preference("browser.download.dir", dir_path)
    options.set_preference("browser.helperApps.neverAsk.saveToDisk", "application/zip,application/x-zip-compressed,application/octet-stream")
    options.add_argument  ("-headless")

    service = webdriver.FirefoxService(log_output = "firefox-webdriver.log" , service_args = ["--log", "debug"])

    driver = webdriver.Firefox(service=service, options=options)
    driver.implicitly_wait(10)

    step = "home"
    try:
        # load website (terms page first, if any)
        driver.get(DATOMATIC)
        print("Loaded no-intro datomatic ...")
        _accept_terms_if_asked(driver)

        # page "Download" > "Daily", directement par son URL plutot qu'en
        # cliquant dans le menu (c'est le menu qui a change en octobre 2026)
        step = "daily"
        driver.get(DAILY_URL)
        _accept_terms_if_asked(driver)
        if not driver.find_elements(By.XPATH, "//input[@name='dat_type']"):
            # repli : navigation par le menu, au cas ou l'URL changerait
            _find(driver, ["//header//a[" + _lower("normalize-space(.)") + "='download']",
                           "/html/body/div/header/nav/ul/li[3]/a"], "menu Download").click()
            _find(driver, ["//header//a[" + _lower("normalize-space(.)") + "='daily']",
                           "/html/body/div/header/div/a[5]"], "lien Daily").click()

        # set the type of dat file
        step = "dat-type"
        _find(driver, [f"//input[@name='dat_type' and @value='{DAT_TYPE_VALUE[key]}']"],
              f"dat_type={DAT_TYPE_VALUE[key]}").click()
        print(f"Set dat type to {key} ...")

        # select "Request" (le bouton d'envoi du formulaire qui contient dat_type)
        step = "request"
        form = "//form[.//input[@name='dat_type']]//"
        _find(driver, [_button_xpath("request", "prepare", scope=form),
                       f"{form}input[@type='submit']"], "bouton Request").click()
        sleep(5)

        # retry loop for download
        step = "download"
        name = None
        timeout = 300
        max_retries = 3

        for attempt in range(max_retries):
            # select "Download"
            _find(driver, [_button_xpath("download"),
                           "/html/body/div/section/article/form/input[2]",
                           "/html/body/div/section/article/div/form[2]/input"], "bouton Download").click()
            print(f"Waiting for download to complete (Attempt {attempt + 1}/{max_retries}) ...")

            time_slept = 0
            while name is None and time_slept <= timeout:
                for f in os.listdir(dir_path):
                    if "No-Intro Love Pack" in f and not f.endswith(".part"):
                        try:
                            with zipfile.ZipFile(os.path.join(dir_path, f)):
                                pass
                            name = f
                            print("No-Intro zip file download completed ...")
                            break
                        except zipfile.BadZipfile:
                            pass

                if name is not None:
                    break

                # wait 5 seconds and check for download completion again
                sleep(5)
                time_slept += 5

            if name is not None:
                break

            print(f"Download timed out after {timeout} seconds ({timeout / 60} minutes). Retrying...")

    except Exception:
        _dump_page(driver, f"{key}-{step}")
        raise

    finally:
        # clean up selenium
        driver.quit()

    if name is None:
        raise FileNotFoundError(f"No-Intro {key} zip file not found after {max_retries} attempts, download failed")
    return name


dir_path = os.path.dirname(os.path.realpath(__file__))

# Dossier plat "no-intro/" : une copie individuelle de chaque dat, pour que le
# manifeste puisse pointer directement dessus (raw.githubusercontent.com) au
# lieu d'obliger a telecharger tout le zip partage pour en extraire un seul.
# replace_directory : il ne reflete que le pack du jour (les dats sont dates,
# sans ca les anciennes versions s'accumulaient), et la copie de la veille
# reste en place si le telechargement echoue.
with replace_directory(os.path.join(dir_path, "no-intro")) as individual_dir:
    for key, value in no_intro_type.items():

        # Download no-intro pack using selenium
        name = _download_pack(key, dir_path)

        #setup archive path and rename
        archive_name = "no-intro.zip" if key == "standard" else f"no-intro_{key}.zip"
        archive_full = os.path.join(dir_path, archive_name)
        os.rename(os.path.join(dir_path, name), os.path.join(dir_path, archive_full))

        # load & extract zip file, there is currently no way to remove files from zip archive
        with zipfile.ZipFile(os.path.join(dir_path, archive_full), mode="r") as orig_archive:
            orig_archive.extractall()

        print("Building new archive ...")
        # delete unneeded files
        if os.path.exists("index.txt"):
            os.remove("index.txt")

        with zipfile.ZipFile(os.path.join(dir_path, archive_full), mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            target_folders = {"No-Intro", "Non-Redump", "Source Code", "Unofficial"}
            for f in os.listdir(dir_path):
                if f in target_folders:
                    print(f"\nAdding {f} dats ...")
                    target_dir = os.path.join(dir_path, f)
                    for x in os.listdir(target_dir):
                        if x.endswith(".dat"):
                            print("Adding to Archive: ", x)
                            filepath = os.path.join(target_dir, x)
                            archive.write(filepath, arcname=x)
                            shutil.copy(filepath, os.path.join(individual_dir, x))
                            os.remove(filepath)
                    shutil.rmtree(target_dir, ignore_errors=True)
            dat_files = archive.namelist()

        print("\nCreating new clrmamepro datfile ...\n")
        # clrmamepro XML file
        tag_clrmamepro = ET.Element("clrmamepro")
        for dat in dat_files:
            print(dat)

            # Check for regex matches before adding to XML
            date_matches = re.findall(regex["date"], dat)
            if not date_matches:
                print(f"\033[93mWarning: skipped {dat} due to invalid date format\033[0m")
                continue
            dat_date = date_matches[0]

            name_matches = re.findall(regex["name"], dat)
            if not name_matches:
                print(f"\033[93mWarning: skipped {dat} due to invalid name format\033[0m")
                continue
            temp_name = name_matches[0][0]

            # section for this dat in the XML file
            tag_datfile = ET.SubElement(tag_clrmamepro, "datfile")

            # XML version
            ET.SubElement(tag_datfile, "version").text = dat_date
            print(dat_date)

            # XML name & description
            ET.SubElement(tag_datfile, "name").text = temp_name
            ET.SubElement(tag_datfile, "description").text = temp_name
            print(temp_name)

            # File tag in XML
            file_name = dat
            file_name = f"{file_name[:-4]}.dat"
            ET.SubElement(tag_datfile, "file").text = file_name
            print(file_name)

            # URL tag in XML : le fichier individuel directement (no-intro/<file>),
            # pas le zip partage — evite tout telechargement+extraction cote client.
            repo = os.environ.get("GITHUB_REPOSITORY", "goldorakiller/auto-datfile-generator")
            ET.SubElement(tag_datfile, "url").text = f"https://raw.githubusercontent.com/{repo}/master/no-intro/{file_name}"

            # Author tag in XML
            ET.SubElement(tag_datfile, "author").text = "no-intro.org"

            # Command XML tag
            ET.SubElement(tag_datfile, "comment").text = "_"

            print("\n")

        # store clrmamepro XML file
        xml_data = ET.tostring(tag_clrmamepro).decode()
        xml_filename = "no-intro.xml" if key == "standard" else f"no-intro_{key}.xml"

        xml_path = os.path.join(dir_path, xml_filename)
        with open(xml_path, "w", encoding="utf-8") as xmlfile:
            xmlfile.write(xml_data)

        print("Finished")
