# Lenovo Live Warranty Lookup Inspection

Inspection conducted live in **Microsoft Edge** via Playwright (`channel="msedge"`, `headless=False`) from an India (`en-in`) session with zero login/proxy. All URLs, DOM selectors, XHR/fetch requests, JSON schemas, and edge-case behaviors below were directly observed during live runs.

---

## 1. Live Entry URLs

- **Canonical / Regional Entry URL:** `https://pcsupport.lenovo.com/in/en/warranty-lookup#/`
  - Navigating to `https://pcsupport.lenovo.com/warranty-lookup` or `https://pcsupport.lenovo.com/in/en/warranty-lookup` redirects/resolves with HTTP `200` to `https://pcsupport.lenovo.com/in/en/warranty-lookup#/` (Title: `Lenovo Warranty Check | Device Warranty Lookup | Lenovo Support IN`).
- **Alternate Product Page Result URL (valid serial):**
  `https://pcsupport.lenovo.com/in/en/products/<product_id_lowercase>/warranty`
  - Example observed for `PG01GTB2`: `https://pcsupport.lenovo.com/in/en/products/laptops-and-netbooks/thinkpad-l-series-laptops/thinkpad-l480-type-20ls-20lt/20lt/20lts5h300/pg01gtb2/warranty`
  - Example observed for `R90MNVU1`: `https://pcsupport.lenovo.com/in/en/products/laptops-and-netbooks/thinkpad-x-series-laptops/thinkpad-x1-yoga-type-20fq-20fr/20fr/20frs37300/r90mnvu1/warranty`
- **Fallback Basic Warranty Page URL (for `IsSupported: false` / `.ibase` lookups):**
  `https://pcsupport.lenovo.com/in/en/basicwarrantylookup?sn=<SERIAL>`
  - Example observed for `INVALID1`: `https://pcsupport.lenovo.com/in/en/basicwarrantylookup?sn=INVALID1` (Title: `Basic Warranty Lookup - Lenovo Support IN`).
- **Public Batch Query Page (observed link on entry page):**
  `https://pcsupport.lenovo.com/in/en/warrantylookup/batchquery` (`Batch Warranty Lookup - Lenovo Support IN`, supports uploading a template file up to 1000 rows per query, service counter `0 / 20000 data-rows`). Not used for per-serial adapter flow, documented for completeness.

---

## 2. Observed DOM Structure & Selectors

### 2.1 Entry Page (`https://pcsupport.lenovo.com/in/en/warranty-lookup#/`)

- **No visible cookie consent modal on initial India load:** Only a footer trigger `<span class="cookie-consent-tool-entrance" role="button">Cookie Consent Tool</span>` is visible.
- **No iframes or Shadow DOM for the lookup widget:** `shadowHosts` count is `0`; only hidden tracking/accessibility iframes (`INDdefaultPropIframe`, `destination_publishing_iframe_lenovo_0`) are present on initial load.
- **Publicly displayed example serials in placeholder:**
  `<span title="Examples : PG01GTB2, R90MNVU1" id="a11y_id_38__label" class="button-placeholder__placeholder">Examples : PG01GTB2, R90MNVU1</span>`
- **Search container & input quirk (critical):**
  - Container: `.basic-search` -> `.three_link_search_input`
  - Input wrapper: `.three_link_search_input .button-placeholder__wrapper`
  - Text input: `.three_link_search_input input.button-placeholder__input`
    - *Note:* The `id`/`name` (`a11y_id_38__input`) is dynamically generated — do **not** target `#a11y_id_38__input`.
    - *Pointer interception quirk:* Directly calling Playwright `.click()` on `input.button-placeholder__input` timed out because `.button-placeholder__wrapper` / placeholder span overlaps the input, and scrolling can place the input under `<header class="navbar ... fixed-top">`. Clicking `.three_link_search_input .button-placeholder__wrapper` (after centering it in the viewport) focuses `input.button-placeholder__input` cleanly (`button-placeholder__wrapper--focused`).
- **Submit button & Enter key behavior:**
  - Desktop Submit button: `.three_link_search_input button.basic-search__suffix-btn` (a second hidden mobile button `.basic-search__suffix-btn.in-mobile` also exists, so scope to `.three_link_search_input` or `:visible`).
  - **Client-side length validation:** The Submit button has `disabled="disabled"` for input lengths **1 to 6** characters and becomes enabled at **>= 7** characters (`7–25` chars per bundle logic; inputs starting with `78` or `1S` trigger `"The format is incorrect"` validation).
  - Pressing `Enter` inside `input.button-placeholder__input` submits the same lookup flow as clicking Submit. If pressed when length `< 7` (tested with `20LT`), it stays on `/warranty-lookup#/` and displays `.basic-search__error-msg`: `"Format is incorrect - Need help finding your serial number? Click here."`.
- **Inline error / not-found selector on `/warranty-lookup#/`:**
  - `p.basic-search__error-msg`
  - Observed text for `PG000000`:
    `"Sorry, no products were found that match that query. - Need help finding your serial number? Click here."`
    and second `<p class="basic-search__error-msg">`:
    `"(For a global site wide search versus a product specific search please use the search bar at the top of the page instead.)"`
- **No autocomplete dropdown:** Typing serials (`PG000000`, `INVALID1`, `PG01GTB2`, `R90MNVU1`) did not render an autocomplete dropdown; lookup occurs upon submit.

### 2.2 Product Warranty Page (`/products/.../<serial>/warranty`)

- **Top summary card:** `#app-psp-warranty` / `.psp-warranty__wrapper` -> `.psp-warranty__status`
  - Status text: `.warranty-status-left` (`"Warranty Status"`) + `.warranty-status-right` (e.g., `"Out of warranty"`)
  - Remaining days: `.remaining_months` (e.g., `"0 Days remaining"`)
  - Timeline summary (`div.newline[role="progressbar"]`): `aria-label` contains month-level summary (`"Warranty expired. Started: Jan. 2019. End: Jan. 2024..."`). Note: Do **not** parse month-year (`Jan. 2019`) when exact `YYYY-MM-DD` dates are available in `Warranty History` or API JSON.
- **Warranty History accordion (`.psp-warranty__details` -> `.warranty-sheet`):**
  - Each warranty row is `.warranty-sheet__cell`.
  - **Important accordion quirk:** Only the first `.warranty-sheet__cell` is expanded on load (`content-shown`); all subsequent rows (including `5Y On-site, 9X5` on `PG01GTB2`) are collapsed with `i.pull-right.cursor-pointer.icon-s-down[role="button"][aria-expanded="false"]`! (Note: hidden duplicate mobile/non-visible nodes can exist, so filter `:visible` before clicking.)
  - Once expanded, each `.warranty-sheet__cell` exposes:
    - Title: `.title-content`
    - Key/value rows: `.detail-property` containing `.property-title` (`ID`, `Start Date`, `Days remaining`, `Status`, `End Date`, `Type`) and `.property-value` (exact `YYYY-MM-DD`, e.g. `2019-01-30`, `2024-01-29`).
- **Secondary serial search box on product pages:**
  - `.sn-input-area input.sn-input-sec-nav.tt-input` + `.sn-title-icon[role="button"]`. (Navigating fresh to `https://pcsupport.lenovo.com/in/en/warranty-lookup#/` for each lookup is cleaner and avoids typeahead state from the previous product.)
- **Embedded page state (`window.ds_warranties`):**
  - The product warranty page injects `window.ds_warranties` containing `BaseWarranties`, `UpmaWarranties`, `ContractWarranties`, `BaseUpmaWarranties`, and `EntireWarrantyPeriod` (`Start` and `End` in epoch milliseconds UTC).

### 2.3 Basic Warranty Lookup Page (`/in/en/basicwarrantylookup?sn=<SERIAL>`)

- **Container:** `.warranty-lookup__wrapper` -> `.lookup-content__basic-info` -> `.product-info .info-content`
- **Label/value rows (`.label-content`):**
  `Serial Number`, `Machine Type`, `Product`, `Ship Date`, `Country/Region`, `Status` (observed `"Not Entitled"` for `INVALID1`, with `"-"` for `Product`, `Ship Date`, `Country/Region`, and `" "` for `Machine Type`).

---

## 3. Observed Network XHR/Fetch Endpoints & JSON Schemas

### 3.1 Product Resolution (`GET`)

- **Endpoint:** `GET https://pcsupport.lenovo.com/in/en/api/v4/mse/getproducts?productId=<SERIAL>`
- **Observed Request Headers:**
  - `x-requested-with: XMLHttpRequest`
  - `accept: application/json, text/javascript, */*; q=0.01`
  - `x-csrf-token: <token>` (present in page `<meta name="_token" content="...">`; also succeeded inside browser context without explicit `x-csrf-token` for `getproducts`)
  - `referer: https://pcsupport.lenovo.com/in/en/warranty-lookup`
- **Observed Responses (HTTP `200`):**
  1. **Found / Supported (`PG01GTB2`):**
     ```json
     [
       {
         "Id": "LAPTOPS-AND-NETBOOKS/THINKPAD-L-SERIES-LAPTOPS/THINKPAD-L480-TYPE-20LS-20LT/20LT/20LTS5H300/PG01GTB2",
         "Guid": "",
         "Brand": "TPG",
         "Name": "L480 (type 20LS, 20LT) Laptops (ThinkPad) - Type 20LT",
         "Serial": "PG01GTB2",
         "Type": "Product.Serial",
         "ParentID": ["..."],
         "Image": "https://download.lenovo.com/images/ProdImageLaptops/l460.jpg",
         "IsChina": 0,
         "IsSupported": true,
         "IsSolutionParent": false
       }
     ]
     ```
     -> Frontend navigates to `https://pcsupport.lenovo.com/in/en/products/<Id.toLowerCase()>/warranty`.
  2. **Not Found — empty array (`PG000000`):**
     `[]` -> Frontend stays on `/warranty-lookup#/` and shows `.basic-search__error-msg` (`"Sorry, no products were found that match that query."`).
  3. **Not Found — unsupported serial record (`INVALID1`):**
     ```json
     [
       {
         "Id": "",
         "Guid": "",
         "Brand": "",
         "Name": "INVALID1",
         "Serial": "INVALID1",
         "Type": "Product.Serial",
         "ParentID": [],
         "IsChina": 0,
         "IsSupported": false
       }
     ]
     ```
     -> Because `IsSupported` is `false`, frontend navigates to `/in/en/basicwarrantylookup?sn=INVALID1`.
  4. **Machine-Type-only query (`20LT`, tested via direct API):**
     Returns multiple objects with `"Type": "Product.MachineType"` / `"Product.SubSeries"` and `"Serial": ""`.
     (Per frontend bundle `app-6f49160003.min.js`, if `getproducts` returns `> 1` objects on serial search, the SPA calls `setMultipleMTResult(...)` rather than auto-redirecting.)

### 3.2 Warranty Entitlements on Product Page (`POST`)

- **Endpoint:** `POST https://pcsupport.lenovo.com/in/en/api/v4/upsell/redport/getIbaseInfo`
- **Observed Request Headers:**
  - `content-type: application/json`
  - `accept: application/json, text/plain, */*`
  - `x-requested-with: XMLHttpRequest`
  - `x-csrf-token: <meta[name="_token"] content>`
  - `x-requested-timezone: Asia/Calcutta`
- **Observed Request Payload:**
  ```json
  {"serialNumber":"PG01GTB2","machineType":"20LT","country":"in","language":"en"}
  ```
- **Observed Response Schema (HTTP `200`, truncated to key warranty fields from `PG01GTB2`):**
  ```json
  {
    "code": 0,
    "msg": {"desc": "Success", "value": null},
    "data": {
      "machineInfo": {
        "buildDate": "2019-01-24",
        "model": "S5H300",
        "product": "20LTS5H300",
        "productName": "L480 (type 20LS, 20LT) Laptops (ThinkPad) - Type 20LT",
        "serial": "PG01GTB2",
        "type": "20LT",
        "shipToCountry": "IN",
        "shipDate": "2019-01-27",
        "baseStartDate": "2019-01-30"
      },
      "baseWarranties": [
        {
          "sdf": "36Y",
          "type": "BASE",
          "category": "MACHINE",
          "deliveryType": "ONSITE",
          "duration": 36,
          "name": "3Y On-site, 9X5",
          "startDate": "2019-01-30",
          "endDate": "2022-01-29",
          "remainingDays": 0
        },
        {
          "sdf": "1YOBAT",
          "type": "BASE",
          "category": "COMPONENT",
          "duration": 12,
          "name": "1YR Battery (On-site Warranty)",
          "startDate": "2019-01-30",
          "endDate": "2020-01-29",
          "remainingDays": 0
        }
      ],
      "upgradeWarranties": [
        {
          "sdf": "UNK",
          "type": "UPGRADE",
          "category": "MACHINE",
          "name": "1Y On-site NBD + Premier Support",
          "startDate": "2019-01-30",
          "endDate": "2020-01-29"
        },
        {
          "sdf": "AS1",
          "type": "UPGRADE",
          "category": "MACHINE",
          "name": "5Y On-site, 9X5 ",
          "startDate": "2019-01-30",
          "endDate": "2024-01-29"
        }
      ],
      "contractWarranties": [],
      "currentWarranty": {
        "sdf": "AS1",
        "type": "UPGRADE",
        "category": "MACHINE",
        "name": "5Y On-site, 9X5 ",
        "startDate": "2019-01-30",
        "endDate": "2024-01-29"
      },
      "regularEndDate": null,
      "oow": true,
      "warrantyStatus": "Out of warranty"
    }
  }
  ```
  - Note: `POST /in/en/api/v4/upsell/redport/availableservices` is also called on the same page and mirrors the exact `ibaseInfo` structure under `data.ibaseInfo`.
  - **Date Selection Rule Observed:**
    - `PG01GTB2`: `baseWarranties` (`MACHINE`) covers `2019-01-30` -> `2022-01-29`; `upgradeWarranties` (`MACHINE`, `5Y On-site, 9X5`) extends coverage to `2024-01-29` (matching `currentWarranty` and the page's timeline `"Started: Jan. 2019. End: Jan. 2024"`).
    - `R90MNVU1`: `baseWarranties` (`MACHINE`) covers `2017-01-27` -> `2020-01-26`; `upgradeWarranties` (`MACHINE`, `3Y On-site + KYD + 3Y Battery`) covers `2017-01-27` -> `2020-01-26`.
    - Taking the earliest `startDate` and latest `endDate` across `MACHINE`-category entries (`baseWarranties`, `upgradeWarranties`, `contractWarranties`, `currentWarranty`) gives the complete machine coverage window (`30-01-2019` to `29-01-2024` for `PG01GTB2`, `27-01-2017` to `26-01-2020` for `R90MNVU1`).

### 3.3 Basic Warranty Lookup Endpoint (`GET`, when routed to `/basicwarrantylookup`)

- **Endpoint:** `GET https://pcsupport.lenovo.com/in/en/api/v4/warranty/getwarrantyandrepair?productid=<SERIAL>.ibase`
- **Observed Response (`INVALID1`):**
  ```json
  {
    "Warranty": {
      "IsSolution": false,
      "ProductId": "/INVALID/INVALID1",
      "BaseProductId": "INVALID1",
      "MachineType": " ",
      "Serial": "INVALID1",
      "Status": false,
      "ContractWarranties": [],
      "BaseUpmaWarranties": [],
      "BaseWarranties": [],
      "UpmaWarranties": [],
      "AodWarranties": [],
      "InstantWarranties": [],
      "SaeWarranties": [],
      "RemainingDays": 0,
      "EntireWarrantyPeriod": {"Start": 0, "End": 0},
      "Source": "IBASE"
    }
  }
  ```
- Also fires `GET /in/en/api/v4/mse/snofound?sn=INVALID1&warrantystatus=0` (`{"StateCode":200,"Message":"2001"}`).

---

## 4. Behavior Matrix & Bot / CAPTCHA Observations

1. **Invalid / Non-existent Serials:**
   - `PG000000` (Submit click and Enter key): `getproducts` returned `[]`; page stayed at `warranty-lookup#/` and displayed `p.basic-search__error-msg` `"Sorry, no products were found that match that query."` -> maps to `NOT FOUND`.
   - `INVALID1` (Submit click and Enter key): `getproducts` returned `IsSupported: false`; page navigated to `/in/en/basicwarrantylookup?sn=INVALID1`, `getwarrantyandrepair` returned `Status: false` with empty warranty lists, and DOM showed `Status: Not Entitled` -> maps to `NOT FOUND`.
   - Short / invalid input (< 7 chars, e.g. `20LT`): Submit button remains `disabled`; Enter shows `"Format is incorrect"` -> maps to `INVALID SERIAL FORMAT`.
2. **Publicly Shown Example Serials (Valid Lookup Behavior):**
   - `PG01GTB2` -> `L480 (type 20LS, 20LT)` -> `Start Date: 2019-01-30` (`30-01-2019`), `End Date: 2024-01-29` (`29-01-2024`).
   - `R90MNVU1` -> `X1 Yoga 1st Gen (Type 20FQ, 20FR)` -> `Start Date: 2017-01-27` (`27-01-2017`), `End Date: 2020-01-26` (`26-01-2020`).
3. **Product ID / Machine Type Disambiguation:**
   - Standard single-serial lookups do **not** ask for a separate Product ID / Machine Type.
   - Submitting a 10-character MTM (`20LTS5H300`) navigated to `/products/.../20lt20lts5h300/warranty` displaying `"Log in or enter your machine's serial number below to view your warranty status"`.
   - Bundle code (`app-6f49160003.min.js`) handles `getproducts` returning `> 1` objects via `setMultipleMTResult(...)` (multiple machine types). If encountered without a product ID, the adapter should not guess and should return `PRODUCT ID NOT AVAILABLE`.
4. **Bot Detection / CAPTCHA / Rate Limits:**
   - **Akamai Bot Manager & mPulse are active:** Live network logs captured Akamai sensor POSTs (`/lNhYYU/hJ-J/...`), Akamai cookies (`ak_bmsc`, `bm_sz`, `_abck`, `bm_sv`), and mPulse (`c.go-mpulse.net` with `plugins=AK,...`).
   - **No interactive CAPTCHA or HTTP 403/429 block occurred** across our live headed Edge inspection runs when respecting polite delays (`~3.5s` between queries).
   - **Risk:** Aggressive headless scraping or zero-delay loops could trigger Akamai `_abck` challenge/403 blocks. Always use headed Edge (`channel="msedge"`, `headless=False`), polite 3–8s delays, and detect challenge/block pages via `captcha_handler`.
