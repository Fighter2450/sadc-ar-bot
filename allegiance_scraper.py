"""
AllegianceMD Scraper
Logs in, runs charge validation reports for E0486 and K1027,
and returns structured patient/doctor/charge data.
"""

import os
import time
import traceback
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from webdriver_manager.chrome import ChromeDriverManager

import config

SCREENSHOT_DIR = os.path.dirname(os.path.abspath(__file__))


DOWNLOAD_DIR = os.path.join(SCREENSHOT_DIR, "downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)


def build_driver(headless: bool = False) -> webdriver.Chrome:
    # Auto-headless in CI (GitHub Actions sets CI=true)
    if os.environ.get("CI", "").lower() in ("true", "1", "yes"):
        headless = True

    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1400,900")
    # Auto-download to DOWNLOAD_DIR without prompts
    prefs = {
        "download.default_directory": DOWNLOAD_DIR,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
    }
    options.add_experimental_option("prefs", prefs)
    service = Service(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=options)


def wait_for(driver, by, value, timeout=20):
    return WebDriverWait(driver, timeout).until(
        EC.presence_of_element_located((by, value))
    )


def wait_clickable(driver, by, value, timeout=20):
    return WebDriverWait(driver, timeout).until(
        EC.element_to_be_clickable((by, value))
    )


def screenshot(driver, name):
    path = os.path.join(SCREENSHOT_DIR, name)
    driver.save_screenshot(path)
    print(f"[*] Screenshot saved: {path}")
    return path


def login(driver) -> bool:
    """Log into AllegianceMD using exact field IDs discovered from the live page."""
    print(f"[*] Navigating to {config.ALLEGIANCE_URL}")
    driver.get(config.ALLEGIANCE_URL)
    time.sleep(3)

    try:
        # Account number — id="account"
        acct = wait_clickable(driver, By.ID, "account", timeout=15)
        acct.clear()
        acct.send_keys(config.ALLEGIANCE_ACCOUNT)
        print(f"[+] Account number entered: {config.ALLEGIANCE_ACCOUNT}")

        # Username — id="username"
        user = wait_clickable(driver, By.ID, "username", timeout=10)
        user.clear()
        user.send_keys(config.ALLEGIANCE_USERNAME)
        print(f"[+] Username entered: {config.ALLEGIANCE_USERNAME}")

        # Password — id="password"
        pwd = wait_clickable(driver, By.ID, "password", timeout=10)
        pwd.clear()
        pwd.send_keys(config.ALLEGIANCE_PASSWORD)
        print("[+] Password entered")

        # Login button — <a id="clickBTN">
        login_btn = wait_clickable(driver, By.ID, "clickBTN", timeout=10)
        login_btn.click()
        print("[+] Login button clicked")

        time.sleep(4)

        # Check if we're past the login page
        current_url = driver.current_url
        page_source = driver.page_source.lower()

        if "username is required" in page_source or "password is required" in page_source:
            print("[!] Login validation error — check credentials")
            screenshot(driver, "login_error.png")
            return False

        # Check if still on login page (real failure)
        if "loginpanel" in page_source and "clickbtn" in page_source:
            print("[!] Still on login page — credentials may be wrong")
            screenshot(driver, "login_error.png")
            return False

        screenshot(driver, "post_login.png")
        print(f"[+] Logged in successfully. Current URL: {current_url}")
        return True

    except Exception as e:
        print(f"[!] Login failed: {e}")
        traceback.print_exc()
        screenshot(driver, "login_fail.png")
        return False


def inspect_dashboard(driver):
    """Print all nav links visible after login so we can map navigation."""
    print("[*] Inspecting dashboard navigation...")
    time.sleep(2)

    links = driver.find_elements(By.TAG_NAME, "a")
    print(f"[*] Found {len(links)} links on dashboard:")
    for lnk in links[:60]:  # first 60
        txt = (lnk.text or "").strip()
        href = lnk.get_attribute("href") or ""
        if txt:
            print(f"    '{txt}' -> {href[:80]}")

    screenshot(driver, "dashboard.png")


def navigate_to_charge_validation(driver) -> bool:
    """
    Confirmed path: Reports tab -> Charge Validation (opens in a new window).
    """
    print("[*] Navigating to Reports -> Charge Validation...")

    main_window = driver.current_window_handle

    # Click the Reports top-nav tab
    reports_tab = WebDriverWait(driver, 10).until(
        EC.element_to_be_clickable((By.XPATH, "//a[contains(.,'Reports')]"))
    )
    reports_tab.click()
    time.sleep(2)
    print("[+] Clicked Reports tab")

    # Click 'Charge Validation' from the Billing Reports list
    cv_link = WebDriverWait(driver, 10).until(
        EC.element_to_be_clickable((By.XPATH,
            "//a[normalize-space(text())='Charge Validation']"
        ))
    )
    cv_link.click()
    time.sleep(3)

    # Switch to new window if one opened
    all_windows = driver.window_handles
    if len(all_windows) > 1:
        new_window = [w for w in all_windows if w != main_window][-1]
        driver.switch_to.window(new_window)
        time.sleep(2)
        print(f"[+] Switched to Charge Validation window: {driver.current_url}")
    else:
        print("[+] Charge Validation opened in same window")

    screenshot(driver, "charge_validation_page.png")

    # Dump all inputs so we know the filter field names
    inputs = driver.find_elements(By.TAG_NAME, "input")
    selects = driver.find_elements(By.TAG_NAME, "select")
    print(f"[*] Form fields on Charge Validation page ({len(inputs)} inputs, {len(selects)} selects):")
    for el in inputs:
        print(f"    input: id={el.get_attribute('id')!r} name={el.get_attribute('name')!r} "
              f"type={el.get_attribute('type')!r} placeholder={el.get_attribute('placeholder')!r}")
    for el in selects:
        print(f"    select: id={el.get_attribute('id')!r} name={el.get_attribute('name')!r}")

    return True


def get_doctor_from_warning_popups(driver) -> dict:
    """
    After results load in the Charge Validation table, click each patient name row,
    read the WARNING popup to determine which doctor saw the patient.

    WARNING blank => Dr. Chenet
    WARNING shows name => Dr. Murrer or Dr. Klein

    Returns: dict mapping patient_account -> doctor_name
    """
    import re

    print("[*] Reading WARNING popups to identify doctors...")
    account_to_doctor = {}
    main_window = driver.current_window_handle

    # Strategy: find all clickable rows/cells in the results table.
    # AllegianceMD uses <a> tags, onclick on <td>, or onclick on <tr> for patient rows.
    # We try several XPath strategies to find patient name cells.

    def find_patient_click_targets():
        """Try multiple strategies to find clickable patient name elements."""
        strategies = [
            # 1. <a> tags inside tbody that contain patient-like text (LASTNAME, FIRSTNAME)
            "//tbody//tr//td//a[contains(text(),',')]",
            # 2. <td> with onclick attribute in tbody rows
            "//tbody//tr//td[@onclick][1]",
            # 3. Any <td> in a row that has onclick on the <tr>
            "//tbody//tr[@onclick]//td[1]",
            # 4. Spans with onclick
            "//tbody//tr//td//span[@onclick]",
            # 5. Cells in bold rows (patient header rows tend to be bold)
            "//tbody//tr[.//b]//td[1]",
            # 6. Any element with onclick containing 'patient' or 'encounter' or 'popup'
            "//*[contains(@onclick,'patient') or contains(@onclick,'encounter') or contains(@onclick,'Popup') or contains(@onclick,'popup')]",
        ]
        for xpath in strategies:
            els = driver.find_elements(By.XPATH, xpath)
            if els:
                print(f"[+] Found {len(els)} click targets with: {xpath}")
                return els
        return []

    click_targets = find_patient_click_targets()

    if not click_targets:
        print("[!] No clickable patient elements found — trying JS inspection...")
        # Dump onclick attributes of all tbody rows for debugging
        try:
            js_result = driver.execute_script("""
                var rows = document.querySelectorAll('tbody tr');
                var info = [];
                for (var i = 0; i < Math.min(rows.length, 30); i++) {
                    var r = rows[i];
                    var onclick = r.getAttribute('onclick') || '';
                    var text = r.innerText ? r.innerText.substring(0,80) : '';
                    // check cells too
                    var cells = r.querySelectorAll('td');
                    var cellOnclick = '';
                    for (var j = 0; j < cells.length; j++) {
                        var co = cells[j].getAttribute('onclick');
                        if (co) { cellOnclick = co.substring(0,80); break; }
                    }
                    // check links
                    var links = r.querySelectorAll('a');
                    var linkText = '';
                    for (var k = 0; k < links.length; k++) {
                        linkText += links[k].textContent.trim().substring(0,40) + ' | ';
                    }
                    info.push({
                        row: i,
                        text: text.substring(0,80),
                        onclick: onclick.substring(0,100),
                        cellOnclick: cellOnclick,
                        linkText: linkText.substring(0,100)
                    });
                }
                return JSON.stringify(info);
            """)
            print("[*] JS row inspection:")
            import json
            rows_info = json.loads(js_result)
            for ri in rows_info[:20]:
                print(f"    Row {ri['row']}: text={ri['text']!r} onclick={ri['onclick']!r} "
                      f"cellOnclick={ri['cellOnclick']!r} links={ri['linkText']!r}")
        except Exception as e:
            print(f"[!] JS inspection failed: {e}")
        screenshot(driver, "no_click_targets.png")
        return {}

    # Deduplicate — keep only unique elements
    seen_text = set()
    unique_targets = []
    for el in click_targets:
        txt = (el.text or "").strip()
        if txt and txt not in seen_text:
            seen_text.add(txt)
            unique_targets.append((txt, el))

    print(f"[+] Processing {len(unique_targets)} unique patient click targets")
    screenshot(driver, "before_popup_clicks.png")

    for idx, (patient_text, el) in enumerate(unique_targets):
        print(f"[*] [{idx+1}/{len(unique_targets)}] Clicking: {patient_text[:60]}")

        try:
            # Scroll element into view
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
            time.sleep(0.5)

            # Get window count before click
            windows_before = set(driver.window_handles)

            # Click the element
            try:
                el.click()
            except Exception:
                driver.execute_script("arguments[0].click();", el)

            time.sleep(2)

            # Check if a new window opened
            windows_after = set(driver.window_handles)
            new_windows = windows_after - windows_before

            doctor = "Chenet"  # default

            if new_windows:
                # Switched to a new popup window
                popup_handle = list(new_windows)[0]
                driver.switch_to.window(popup_handle)
                time.sleep(2)
                screenshot(driver, f"popup_{idx+1}.png")

                # Get visible text (not HTML source) to find WARNING section
                popup_text = ""
                try:
                    popup_text = driver.find_element(By.TAG_NAME, "body").text
                except Exception:
                    popup_text = driver.page_source

                print(f"    Popup visible text (first 500):\n{popup_text[:500]!r}")
                doctor = _extract_doctor_from_warning(popup_text)
                print(f"    -> Doctor from new window: {doctor}")

                driver.close()
                driver.switch_to.window(main_window)
                time.sleep(1)

            else:
                # Look for an inline modal/dialog that appeared
                time.sleep(1)
                screenshot(driver, f"popup_{idx+1}.png")
                # Use body text for WARNING scanning, not raw HTML
                try:
                    page_source = driver.find_element(By.TAG_NAME, "body").text
                except Exception:
                    page_source = driver.page_source

                # Check if a modal appeared
                modal_xpath_list = [
                    "//div[contains(@class,'ui-dialog') and contains(@style,'display') and not(contains(@style,'none'))]",
                    "//div[contains(@class,'modal') and not(contains(@style,'display: none'))]",
                    "//div[@role='dialog']",
                    "//div[contains(@class,'popup')]",
                    "//div[contains(@class,'overlay')]",
                    "//div[contains(@id,'popup')]",
                    "//div[contains(@id,'dialog')]",
                ]
                modal_found = None
                for mxpath in modal_xpath_list:
                    modals = driver.find_elements(By.XPATH, mxpath)
                    visible = [m for m in modals if m.is_displayed()]
                    if visible:
                        modal_found = visible[0]
                        break

                if modal_found:
                    modal_text = modal_found.text
                    print(f"    Modal text (first 300): {modal_text[:300]!r}")
                    doctor = _extract_doctor_from_warning(modal_text)
                    print(f"    -> Doctor from modal: {doctor}")

                    # Close the modal
                    _close_modal(driver, modal_found)
                    time.sleep(1)
                else:
                    # Check if page itself changed (full page navigation)
                    if "warning" in page_source.lower():
                        doctor = _extract_doctor_from_warning(page_source)
                        print(f"    -> Doctor from page WARNING: {doctor}")
                        # Navigate back
                        driver.back()
                        time.sleep(2)
                    else:
                        print(f"    [!] No popup found after click — defaulting to Chenet")

            # Map patient account to doctor
            # Extract account number from the row text if possible
            account = _extract_account_from_text(patient_text)
            if account:
                account_to_doctor[account] = doctor
                print(f"    -> Mapped account {account} -> {doctor}")
            else:
                # Use patient text as key
                account_to_doctor[patient_text] = doctor

        except Exception as e:
            print(f"    [!] Error processing {patient_text[:40]}: {e}")
            # Try to recover - make sure we're back on the main window
            try:
                if driver.current_window_handle != main_window:
                    driver.switch_to.window(main_window)
            except Exception:
                pass
            continue

    print(f"[+] Doctor detection complete: {account_to_doctor}")
    screenshot(driver, "after_popup_clicks.png")
    return account_to_doctor


def _extract_doctor_from_warning(text: str) -> str:
    """
    Extract doctor name from WARNING section text.
    If WARNING section is blank -> Dr. Chenet
    If WARNING section shows a name -> that name (Murrer or Klein)
    """
    import re

    # Normalize whitespace
    text = text.replace("\xa0", " ").strip()

    # Look for WARNING section
    warning_match = re.search(
        r'WARNING[:\s]*([^\n\r<]{0,120})',
        text, re.IGNORECASE
    )

    if warning_match:
        warning_content = warning_match.group(1).strip()
        print(f"    WARNING section content: {warning_content!r}")

        if not warning_content:
            return "Chenet"

        # Check for known doctor names
        for doc in ["murrer", "klein"]:
            if doc in warning_content.lower():
                return doc.capitalize()

        # Return whatever is there (might be a full name)
        if warning_content:
            return warning_content.strip()

    # No WARNING section found at all -> default Chenet
    return "Chenet"


def _close_modal(driver, modal_el):
    """Attempt to close a modal dialog."""
    # Try close button first
    close_strategies = [
        lambda: modal_el.find_element(By.XPATH, ".//button[contains(.,'Close') or contains(.,'close') or contains(.,'X') or @aria-label='Close']").click(),
        lambda: modal_el.find_element(By.XPATH, ".//a[contains(@class,'close') or contains(.,'Close')]").click(),
        lambda: modal_el.find_element(By.XPATH, ".//span[contains(@class,'close') or contains(@class,'ui-icon-closethick')]").click(),
        lambda: driver.find_element(By.XPATH, "//button[contains(.,'Close')]").click(),
        lambda: driver.find_element(By.XPATH, "//*[contains(@class,'ui-dialog-titlebar-close')]").click(),
    ]
    for strategy in close_strategies:
        try:
            strategy()
            return
        except Exception:
            continue
    # Press Escape as last resort
    from selenium.webdriver.common.keys import Keys
    try:
        modal_el.send_keys(Keys.ESCAPE)
    except Exception:
        pass


def _extract_account_from_text(text: str) -> str:
    """Extract patient account number from row text (e.g. 'AGU314585' or '314585')."""
    import re
    # AllegianceMD accounts are often 3-letter prefix + digits or just digits
    match = re.search(r'\b([A-Z]{2,3}\d{4,8}|\d{5,8})\b', text)
    return match.group(1) if match else ""


def run_search_only(driver, codes_str: str) -> bool:
    """
    Enter CPT codes and click Search. Returns True if successful.
    Does NOT download anything — leaves results table visible for popup reading.
    """
    print(f"[*] Entering CPT codes: {codes_str}")

    try:
        cpt_field = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((By.XPATH, "//input[@name='cpt']"))
        )
        cpt_field.clear()
        cpt_field.send_keys(codes_str)
        print(f"[+] Entered codes in CPT field: {codes_str}")
    except TimeoutException:
        print("[!] CPT field not found")
        screenshot(driver, "filter_fail.png")
        return False

    try:
        search_btn = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((By.XPATH,
                "//button[contains(.,'Search')] | //a[normalize-space(text())='Search']"
                " | //input[@value='Search']"
            ))
        )
        search_btn.click()
        time.sleep(5)
        print("[+] Search submitted")
        screenshot(driver, "report_results.png")
        return True
    except TimeoutException:
        try:
            cpt_field.send_keys(Keys.RETURN)
            time.sleep(5)
            print("[+] Search submitted via Enter")
            return True
        except Exception as e:
            print(f"[!] Search submit failed: {e}")
            return False


def download_excel_from_results(driver) -> str | None:
    """
    Click 'Raw Excel' on the already-visible results page and wait for the download.
    Returns path to the downloaded file, or None.
    """
    import glob

    # Clear old downloads
    for f in glob.glob(os.path.join(DOWNLOAD_DIR, "*.xls*")):
        os.remove(f)

    try:
        excel_btn = WebDriverWait(driver, 10).until(
            EC.element_to_be_clickable((By.XPATH,
                "//a[contains(.,'Raw Excel')] | //button[contains(.,'Raw Excel')]"
                " | //input[contains(@value,'Raw Excel')]"
            ))
        )
        excel_btn.click()
        print("[+] Clicked Raw Excel -- downloading...")
    except TimeoutException:
        print("[!] Raw Excel button not found -- will parse HTML table instead")
        return None

    for _ in range(30):
        time.sleep(1)
        files = glob.glob(os.path.join(DOWNLOAD_DIR, "*.xls*"))
        if files:
            path = files[0]
            print(f"[+] Downloaded: {path}")
            return path

    print("[!] Download timed out")
    return None


def run_search_and_download_excel(driver, codes_str: str) -> str | None:
    """
    Convenience wrapper: search + download in one call.
    Returns path to downloaded .xls file, or None.
    """
    if not run_search_only(driver, codes_str):
        return None
    return download_excel_from_results(driver)


def parse_report_table(driver) -> list[dict]:
    """Parse the results table into a list of record dicts."""
    print("[*] Parsing report table...")
    records = []

    try:
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.XPATH, "//table | //tbody"))
        )
        time.sleep(1)

        # Detect headers
        header_els = driver.find_elements(By.XPATH, "//thead/tr/th | //tr[1]/th")
        headers = [h.text.strip().lower().replace(" ", "_") for h in header_els]
        print(f"[*] Headers: {headers}")

        rows = driver.find_elements(By.XPATH, "//tbody/tr")
        if not rows:
            rows = driver.find_elements(By.XPATH, "//table/tr[position()>1]")

        print(f"[*] Found {len(rows)} data rows")

        for row in rows:
            cells = row.find_elements(By.TAG_NAME, "td")
            if not cells or len(cells) < 2:
                continue
            values = [c.text.strip() for c in cells]

            if headers and len(headers) >= len(values):
                record = {headers[i]: values[i] for i in range(len(values))}
            else:
                # Positional fallback — common AllegianceMD layout
                record = {
                    "patient_name":    values[0] if len(values) > 0 else "",
                    "date_of_service": values[1] if len(values) > 1 else "",
                    "code":            values[2] if len(values) > 2 else "",
                    "doctor":          values[3] if len(values) > 3 else "",
                    "amount":          values[4] if len(values) > 4 else "",
                    "status":          values[5] if len(values) > 5 else "",
                    "_raw":            "|".join(values),
                }

            if any(v for v in record.values()):
                records.append(record)

        print(f"[+] Parsed {len(records)} records")

    except TimeoutException:
        print("[!] No table found on page")
        screenshot(driver, "no_table.png")
    except Exception as e:
        print(f"[!] Parse error: {e}")
        traceback.print_exc()
        screenshot(driver, "parse_error.png")

    return records


def parse_excel_report(excel_path: str) -> list[dict]:
    """
    Parse the Raw Excel file from AllegianceMD Charge Validation.
    The file is HTML-as-XLS with a flat table and these columns:
      pid, patientAccount, claimId, patientLname, patientMname, patientFname,
      dob, sex, financialClass, insuranceName, encounterId, encounterDate,
      providerName, individualNPI, groupNPI, taxId, facilityName,
      fromDate, toDate, cpt, mod, pos, unit, diag1..4,
      createdBy, creationDate, totalPayment, totalAdjustment, balance, total,
      referrerName, policyNumber
    """
    import pandas as pd

    print(f"[*] Parsing Excel: {excel_path}")

    # File is HTML-as-XLS; use pd.read_html
    try:
        tables = pd.read_html(excel_path)
        if not tables:
            print("[!] No tables found in file")
            return []
        df = tables[0]
        print(f"[+] Read {len(df)} rows from Excel")
    except Exception as e:
        print(f"[!] Could not parse Excel: {e}")
        return []

    records = []
    for _, row in df.iterrows():
        lname = str(row.get("patientLname", "")).strip()
        fname = str(row.get("patientFname", "")).strip()
        mname = str(row.get("patientMname", "")).strip()

        if not lname or lname.lower() in ("nan", "patientlname"):
            continue

        patient_name = f"{lname}, {fname}"
        if mname and mname.lower() != "nan":
            patient_name += f" {mname}"

        records.append({
            "patient_name":    patient_name,
            "patient_account": str(row.get("patientAccount", "")).strip(),
            "dob":             str(row.get("dob", "")).split(" ")[0],  # strip time
            "sex":             str(row.get("sex", "")).strip(),
            "insurance_name":  str(row.get("insuranceName", "")).strip(),
            "policy":          str(row.get("policyNumber", "")).strip(),
            "financial_class": str(row.get("financialClass", "")).strip(),
            "doctor":          str(row.get("providerName", "")).strip(),
            "facility":        str(row.get("facilityName", "")).strip(),
            "date_of_service": str(row.get("encounterDate", "")).split(" ")[0],
            "cpt_code":        str(row.get("cpt", "")).strip(),
            "total_charge":    str(row.get("total", "")).strip(),
            "paid":            str(row.get("totalPayment", "")).strip(),
            "adjusted":        str(row.get("totalAdjustment", "")).strip(),
            "balance":         str(row.get("balance", "")).strip(),
            "diag1":           str(row.get("diag1", "")).strip(),
            "referrer":        str(row.get("referrerName", "")).strip(),
        })

    print(f"[+] Parsed {len(records)} patient records from Excel")
    return records


def run_charge_validation_reports() -> dict:
    """
    Full pipeline:
      1. Login
      2. Reports -> Charge Validation (opens new window)
      3. Enter 'E0486,K1027' and click Search  -> results table visible
      4. Click each patient name -> read WARNING popup -> map to doctor
         (blank WARNING = Dr. Chenet; name shown = Dr. Murrer or Dr. Klein)
      5. Click Raw Excel -> download file
      6. Parse Excel into patient/charge records
      7. Merge doctor info from popup step into records
    Returns {'combined': [records]}
    """
    import pandas as pd

    driver   = build_driver(headless=False)
    all_data = {}

    try:
        if not login(driver):
            print("[!] Login failed. Aborting.")
            return {}

        if not navigate_to_charge_validation(driver):
            print("[!] Navigation to Charge Validation failed.")
            return {}

        # Switch to the Charge Validation window
        cv_window = driver.window_handles[-1]
        driver.switch_to.window(cv_window)

        codes_str = ",".join(config.CHARGE_CODES)   # "E0486,K1027"
        print(f"\n{'='*55}")
        print(f"  Charge Validation: CPT = {codes_str}")
        print(f"{'='*55}")

        # STEP A: Search — results table becomes visible
        if not run_search_only(driver, codes_str):
            print("[!] Search failed. Aborting.")
            return {}

        # STEP B: Read WARNING popups to detect which doctor saw each patient
        print("\n[*] STEP B: Doctor identification from WARNING popups...")
        account_to_doctor = {}
        try:
            account_to_doctor = get_doctor_from_warning_popups(driver)
            print(f"[+] Doctor map: {account_to_doctor}")
        except Exception as e:
            print(f"[!] WARNING popup detection failed: {e}")
            traceback.print_exc()

        # STEP C: Download Raw Excel (results still on screen)
        print("\n[*] STEP C: Downloading Raw Excel report...")
        excel_path = download_excel_from_results(driver)

        # STEP D: Parse records and merge doctors
        if excel_path:
            records = parse_excel_report(excel_path)

            # Override 'doctor' field using WARNING popup results
            if account_to_doctor:
                for rec in records:
                    acct = rec.get("patient_account", "")
                    name = rec.get("patient_name", "")
                    if acct and acct in account_to_doctor:
                        rec["doctor"] = account_to_doctor[acct]
                    else:
                        # Fuzzy match by name key
                        for key, doc in account_to_doctor.items():
                            if key and name and (
                                key.upper() in name.upper() or
                                name.upper() in key.upper()
                            ):
                                rec["doctor"] = doc
                                break
                print(f"[+] Merged doctor info for {len(account_to_doctor)} account(s)")

            all_data["combined"] = records
        else:
            # Fallback: parse HTML table
            print("[*] Falling back to HTML table parsing...")
            records = parse_report_table(driver)
            for r in records:
                r["charge_code"] = codes_str
                # Apply doctor from popup map if possible
                acct = r.get("patient_account", "")
                if acct in account_to_doctor:
                    r["doctor"] = account_to_doctor[acct]
            all_data["combined"] = records

        print(f"\n[+] Total records collected: {len(records)}")

    except Exception as e:
        print(f"[!] Fatal error: {e}")
        traceback.print_exc()
        screenshot(driver, "fatal_error.png")

    finally:
        time.sleep(2)
        driver.quit()
        print("[*] Browser closed")

    # Save to CSV and print summary
    if all_data:
        all_records = []
        for v in all_data.values():
            all_records.extend(v)

        df = pd.DataFrame(all_records)
        csv_path = os.path.join(SCREENSHOT_DIR, "charge_data.csv")
        df.to_csv(csv_path, index=False)
        print(f"\n[+] Saved {len(all_records)} records to {csv_path}")

        print("\n=== Records by Doctor ===")
        for doc, grp in df.groupby("doctor"):
            print(f"\n  Dr. {doc} ({len(grp)} record(s)):")
            for _, row in grp.iterrows():
                name    = row.get("patient_name", "?")
                balance = row.get("balance", "")
                cpt     = row.get("cpt_code", "")
                print(f"    - {name}  |  CPT: {cpt}  |  Balance: ${balance}")

    return all_data
