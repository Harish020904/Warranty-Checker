# Dell India Live Warranty Lookup Inspection

> **Browser tested:** Real Microsoft Edge via Playwright (`channel="msedge"`, `headless=False`)  
> **Scope:** Strictly live read-only inspection of Dell India (`en-in`) public support & warranty pages and their browser-session network calls. Every URL, selector, status code, and JSON field below was directly observed in live browser sessions.

---

## 1. Live Entry URLs & Redirects

1. **Dell India Support Home:**  
   `https://www.dell.com/support/home/en-in` (`HTTP 200`, title: `Support Home | Dell India`)
   - Contains the `"Manage Support Services"` link (`#reviewservices`), pointing to `https://www.dell.com/support/home/en-in?app=warranty`.
   - Masthead navigation also includes menuitem `"Support Services & Warranty"` -> `//www.dell.com/support/contractservices/en-in/`.

2. **Warranty Landing Page (Canonical):**  
   Navigating to `https://www.dell.com/support/home/en-in?app=warranty` redirects (`301` -> `/support/contractservices/` -> `301`):  
   `https://www.dell.com/support/contractservices/en-in/` (`HTTP 200`, title: `Support Services & Warranty | Dell India`)
   - Prompt text: `"Find Your Support Services Status"` / `"Enter a Dell Service Tag or a Dell EMC Product ID."`

3. **Direct Service Tag Warranty Route (Observed Redirect Behavior):**  
   `https://www.dell.com/support/home/en-in/product-support/servicetag/<TAG>/warranty` -> `301` -> `https://www.dell.com/support/product-details/en-in/servicetag/<TAG>/warranty`, which then resolves depending on the tag:
   - **Registered Service Tag** (e.g., `0000000`, `ZZZZZZZ`, `9999991`): redirects/pushes to `/support/product-details/en-in/servicetag/<TAG>/overview` (`HTTP 200`), or returns `productdetails` MFE markup. Note that under Playwright (`navigator.webdriver === true`), its internal warranty sub-call `POST /support/contractservices/en-in/entitlement/dep/inline` is blocked with `HTTP 403` (`AkamaiGHost`).
   - **Non-existent Tag** (e.g., `NONEX99`, `BADTAG!`): `302` -> `https://www.dell.com/support/home/en-in?IsTag=true&Selection=<TAG>&IsInvalidSelection=True` (`HTTP 200`), revealing the warning bar `#divValMsgEntryError`.
   - **Restricted / EMC-style Serial** (`INVALID`): `302` -> `/dci/fp/session/authorize` -> `/di/idp/dwa/authorize` (`Sign In | Dell`).

---

## 2. Exact DOM Structure

Inspection confirmed **zero lookup iframes and zero Shadow DOM (`shadowHosts: []`)** on both `support/home/en-in` and `support/contractservices/en-in/`.

### 2.1 Cookie Consent Banner (OneTrust)
Overlaps page inputs on first visit until dismissed:
- Banner container: `#onetrust-banner-sdk`
- Accept button: `#onetrust-accept-btn-handler` (`"Accept All"`)
- Reject button: `#onetrust-reject-all-handler` (`"Decline All"`)
- Preference button / close: `#onetrust-pc-btn-handler` (`"Manage"`), `.ot-floating-button__close`

(Only hidden utility iframes such as `iframe.ot-text-resize` were observed.)

### 2.2 Search / Lookup Widget (`esupport-searchproduct-mfe#mfe-searchproduct`)
Mounted inside `#divHomeDashboard`:
- **Serial / Service Tag / EMC Product ID input:** `input#homemfe-dropdown-input[name="homemfe-dropdown-name"]` (`aria-label="homemfe-input-dropdown"`, `class="dds__input-text"`)
- **Submit button:** `button#btnSubmit` (`"Search"`, `class="dds__button dds__button--md"`)
- **Loading spinner:** `#txtEsSpin`
- **No-match warning bar:** `#divValMsgEntryError` (hidden by class `dds__message-bar--hide` until triggered) containing `#spanValMsgEntryError`:  
  `"There is no match for that Service Tag or product ID. Please try again, auto-detect or choose from all products"`
- **Unauthorized warning bar:** `#divUnAuthMsgEntryError` containing `#spanUnAuthMsgEntryError`:  
  `"You are not authorized to view this product..."`
- **Product identifier help trigger:** `a#productIdentifierPopup` (`"How to find your product identifier"`), opening modal content mentioning Service Tag (`ABCD123`), Express Service Code (`224537145587`), and `"For infrastructure products: Locate a Service Tag, Serial Number, Product ID, or PSNT."` No separate mandatory Product ID prompt is shown for Service Tags.
- **Note on Masthead Search:** `input#mh-search-input` / `button.mh-search-submit` is Dell's general Coveo site search, **not** the Service Tag warranty lookup widget.

### 2.3 Product Details MFE (`esupport-productdetails-mfe#mfe-productdetails`)
Returned by `GET /support/productsmfe/en-in/productdetails?...` and hydrated by `productdetails.min.js`:
- Support status container: `#divSupportSvcProduct`
- Plan display name: `#warrantydisplaytext`
- Status & end date text: `#warrantystatusenddatetext` or `#warrantystatustextdate`

---

## 3. Anti-Bot / Akamai Behavior & Blocked vs. Working Endpoints

1. **Bot Detection Signals Observed:**
   - Playwright's Chromium/Edge instance has `navigator.webdriver === true`.
   - `visitorapi.min.js` logs `"Data context - Bot detected"`.
   - Akamai Bot Manager (`_abck`, `bm_sz`, `bm_s`, `bm_so`, `/Q8lEL16G9DrrCtJjbg/...`, `/akam/13/b007844`) monitors sensor telemetry.
   - No interactive visual CAPTCHA (`reCAPTCHA` / `hCaptcha` / `Turnstile`) appeared during normal read-only inspection, though `HTTP 403` HTML responses from `server: AkamaiGHost` (`<TITLE>Access Denied</TITLE>`) occurred on specific form/overview endpoints below.

2. **Endpoints Blocked (`HTTP 403 AkamaiGHost`) Under Playwright Edge:**
   - `POST /support/assetdiscovery/en-in/validate/asset` (called by `searchproduct.min.js` when clicking `#btnSubmit`) -> `403 Access Denied` HTML, causing silent UI parse failure (`SyntaxError: Unexpected token '<'`).
   - `POST /support/contractservices/en-in/entitlement/dep/inline` (called on `/product-details/.../overview`) -> `403 Access Denied` HTML.
   - `POST /support/contractservices/en-in/entitlement/details` (called by `init-view-details-dds.min.js` review drawer) -> `403 Access Denied` HTML.
   - `POST /support/home/en-in/productdetect/getproduct` -> `403`.
   - `POST /support/search/en-in/entryselection/ValidateEntityJSON` -> `403`.

3. **Official Browser-Session JSON Endpoints Working (`HTTP 200 OK`) in Real Edge:**
   Identified from Dell's own bundles (`warranty-jp-dds.min.js` and `productdetails.min.js`). Calling them via in-page `fetch(..., {credentials: "include"})` inside the loaded Edge session on either `https://www.dell.com/support/contractservices/en-in/` or `https://www.dell.com/support/home/en-in` succeeded with `HTTP 200 OK` across all tested assets:

   - **Step A — Resolve Asset Format & Encrypted Asset ID:**
     - **Primary:** `POST https://www.dell.com/support/contractservices/en-in/af`  
       Headers: `Content-Type: application/json`, `X-Robots-Tag: noindex`  
       Payload: `{"identifier": "<SERIAL>"}`  
       Response (`200 OK`, `application/json`): `{"af": <int>, "ea": "<encrypted_asset_id>"}`
       - Observed `af` values & mapping (`productdetails.min.js` / `warranty-jp-dds.min.js`):
         - `0` -> `"servicetag"`
         - `1` -> `"serialnumber"` (Dell EMC / serialized asset)
         - `2` -> `"mcc"`
         - `3` -> `"mvs"`
         - `-1` -> Invalid / unknown asset (`ea` is still returned, and Step B returns `warrantyResponseCode: "204"`).
     - **Fallback (`GET`):** `GET https://www.dell.com/support/components/detectproduct/encvalue/<SERIAL>?appname=warranty`  
       Response (`200 OK`, plain text): encrypted `<ea>` token string.

   - **Step B — Fetch Support Services & Warranty Dates:**
     - **Endpoint:** `POST https://www.dell.com/support/contractservices/en-in/entitlement/contractservicesapi/v1`  
       Headers: `Content-Type: application/json`  
       Payload:
       ```json
       {
         "assetFormat": "servicetag",
         "assetId": "<ea>",
         "appName": "home"
       }
       ```
     - **Observed `200 OK` JSON Schema:**
       - `warrantyResponseCode`: `"200"` or `"204"`
       - `warrantyResponseErrorMessage`: `null` or `"Invalid asset."`
       - `onSupport`: `boolean`
       - `offSupportReason`: `string | null`
       - `supportServicesText`: `"Support Services and Warranty"` or `"Contract Status"`
       - `supportServicesHeading`: `"We found your Support Services status"` or `"Your Support Service details are unavailable"`
       - `isIssueWithAsset`: `boolean`
       - `issueWithSupportServicesText`: `string | null` (`"Issue with Support Services"`)
       - `warrantyDisplayName`: e.g. `"ProSupport Plus"`, `"Basic Support"`, or `null`
       - `warrantyType`: e.g. `"PROSUPPORTPLUS"`, `"BASIC"`, or `null`
       - `warrantyStatusText`: `"Ending on"` or `null`
       - `warrantyStatusActiveText`: `"Active"` or `null`
       - `warrantyStartDate`: English long month format `"%B %d, %Y"` (e.g., `"October 30, 2023"`, `"January 8, 2026"`) or `null`
       - `warrantyEndDate`: English long month format `"%B %d, %Y"` (e.g., `"October 31, 2028"`, `"January 8, 2076"`) or `null`
       - `warrantyStartDateUtc` / `warrantyEndDateUtc`: nullable UTC date fields
       - `daysRemaining`: string number (e.g., `"703"`) or `null`
       - `isEOSLReached`: `boolean`
       - `isMaxRestriction`: `boolean`

---

## 4. Live Observed Lookup Behavior Matrix

| Input Tested | `/af` Response | `/contractservicesapi/v1` Response | Observed Meaning / Mapped Status |
| :--- | :--- | :--- | :--- |
| `0000000` | `{"af": 0, "ea": "U0R4..."}` | `warrantyResponseCode: "200"`, `onSupport: true`, `warrantyDisplayName: "ProSupport Plus"`, `warrantyStartDate: "October 30, 2023"`, `warrantyEndDate: "October 31, 2028"` (`PowerVault LTO7`) | Valid active support (`OK`: `30-10-2023` .. `31-10-2028`) |
| `ZZZZZZZ` | `{"af": 0, "ea": "MXU1..."}` | `warrantyResponseCode: "200"`, `onSupport: true`, `warrantyDisplayName: "Basic Support"`, `warrantyStartDate: "January 8, 2026"`, `warrantyEndDate: "January 8, 2076"`, `isEOSLReached: true` (`Dell 1700/n Mono Laser Printer`) | Valid registered asset (`OK`: `08-01-2026` .. `08-01-2076`) |
| `ABCD123` (Dell help modal sticker example) | `{"af": 0, "ea": "QUNM..."}` | `warrantyResponseCode: "200"`, `onSupport: false`, `isIssueWithAsset: true`, `warrantyStartDate: null`, `warrantyEndDate: null`, `supportServicesHeading: "Your Support Service details are unavailable"` (`Dell Dock – WD19S`) | Recognized peripheral/dock with no entitlement dates published (`NOT FOUND` with `"Your Support Service details are unavailable"`) |
| `NONEX99` | `{"af": -1, "ea": "UUsx..."}` | `{"warrantyResponseCode": "204", "warrantyResponseErrorMessage": "Invalid asset."}` | Non-existent Service Tag (`NOT FOUND`) |
| `BADTAG!` | `{"af": -1, "ea": "dXVE..."}` | `{"warrantyResponseCode": "204", "warrantyResponseErrorMessage": "Invalid asset."}` | Non-existent / invalid characters (`NOT FOUND`) |
| `X123456` | `{"af": -1, "ea": "dDJJ..."}` | `{"warrantyResponseCode": "204", "warrantyResponseErrorMessage": "Invalid asset."}` | Non-existent Service Tag (`NOT FOUND`) |
| `INVALID` | `{"af": 1, "ea": "blNx..."}` | `warrantyResponseCode: "200"`, `supportServicesText: "Contract Status"`, `onSupport: false`, `isIssueWithAsset: true`, `warrantyStartDate: null`, `warrantyEndDate: null` (direct URL redirects to Sign In) | Dell EMC / `serialnumber` restricted asset (`MANUAL CHECK NEEDED`) |

**Key takeaway:** Do **not** assume `0000000` or `ZZZZZZZ` are invalid on Dell — Dell's live database assigns real products (`PowerVault LTO7`, `Dell 1700/n`) and real warranty dates to both! Use tags such as `NONEX99`, `BADTAG!`, or `X123456` for true non-existent Service Tag tests.

---

## 5. Recommendations for `vendors/dell.py` & `config/vendors.json`

1. Use `https://www.dell.com/support/contractservices/en-in/` as the primary landing URL (and keep compatibility with `https://www.dell.com/support/home/en-in`, as both share the `https://www.dell.com` origin and allow same-origin `fetch(..., {credentials: "include"})` calls to `/af` and `/entitlement/contractservicesapi/v1`).
2. Keep the real Edge browser (`channel="msedge"`, `headless=False`) open on the Dell support page, dismiss `#onetrust-accept-btn-handler` if visible, check for any interactive CAPTCHA / Akamai block page before/during lookups, and invoke the official `/af` -> `/entitlement/contractservicesapi/v1` endpoints inside the browser context rather than clicking `#btnSubmit` (which hits Akamai-blocked `/validate/asset`).
3. Parse `warrantyStartDate` / `warrantyEndDate` (and UTC fallbacks) with `core.dates.parse_date(..., date_hint=date_format)` where `date_format` defaults to `"%B %d, %Y"`.
4. Maintain 3–8 second polite pacing between queries (`min_delay_sec` / `max_delay_sec`) and retry up to `max_retries` times on transient HTTP `403`/`429`/network errors without exceeding retry budgets.
