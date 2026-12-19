# Apple Live Warranty Lookup Inspection

> **Browser tested:** Real Microsoft Edge via Playwright (`channel="msedge"`, `headless=False`)  
> **Scope:** Live read-only inspection of Apple's official Check Coverage page (`checkcoverage.apple.com`) and Next.js frontend bundles (`3235-dd6ae77a9185e362.js`, `app/global-error-f79d8b9cfa05b9b3.js`, `app/page-3d2f8a69229039bf.js`) on 2026-12-17.

---

## 1. Live Entry URL & Redirects

- **Entry URL:** `https://checkcoverage.apple.com/` -> `HTTP 307` -> `https://checkcoverage.apple.com/?locale=en_IN` (`HTTP 200`, title: `View Coverage - AppleCare & Warranty`)
- **Result Routes (observed in router logic):**
  - Success: `/coverage?locale=en_IN`
  - Error / Unverified serial: `/error?errorCode=...&locale=en_IN`

---

## 2. Exact DOM Structure & Form Flow

- **Iframes:** `[]` (none). **Shadow DOM:** only `NEXT-ROUTE-ANNOUNCER#`.
- **Serial Input:** `input#serial-number-input.form-textbox-input` (`maxlength="18"`, `aria-label="Enter a serial number to see basic product details."`).
- **Visual CAPTCHA (Always Present on Anonymous Lookup):**
  - Image: `img.captcha-image.form-captcha-image` (`alt="captcha"`, base64 JPEG from `/api/v1/captcha`)
  - Input: `input#captcha-input.form-textbox-input` (`maxlength="12"`, `aria-label="Enter CAPTCHA"`)
  - Inline CAPTCHA error: `#captcha-input_error`, `.form-message-wrapper`
  - Refresh / Audio controls: `button#captcha-refresh-btn` (`"New Code"`), `"Audio Code"`
- **Submit Button:** `button.sign-in-button[type="submit"]` (`"Submit"`, stays `disabled` until both serial and CAPTCHA fields are populated cleanly).

---

## 3. Observed Network Endpoints & Error States

1. **Load CAPTCHA (`GET`):**  
   `GET https://checkcoverage.apple.com/api/v1/captcha?locale=en_IN` (`200 OK`)
2. **Validate Serial + CAPTCHA (`POST`):**  
   `POST https://checkcoverage.apple.com/api/v1/captchaValidate?locale=en_IN`
   - Payload: `{"serialInput": "<SERIAL>", "answer": "<USER_CAPTCHA>", "captchaType": "..."}`
   - **Bad / Expired CAPTCHA:** `error.type === "INLINE"` -> displays inline message under `#captcha-input_error` and fetches a fresh CAPTCHA image (`/api/v1/captcha?...`).
   - **Invalid / Unverifiable Serial or Backend Error:** `error` without `INLINE` redirects to `/error?errorCode=...` displaying `"Unable to verify serial number. Please try again."` or `"Sorry, we're unable to display coverage details."` -> maps to `NOT FOUND`.
   - **Success:** `response.data` present -> routes to `/coverage?locale=en_IN`.

---

## 4. Adapter Rules for `vendors/apple.py`

- **Human-only CAPTCHA policy:** Never attempt to read/OCR `img.captcha-image`. Always:
  1. Navigate to `https://checkcoverage.apple.com/`.
  2. Fill `#serial-number-input`.
  3. Scroll CAPTCHA into view, call `page.bring_to_front()`, and call `captcha_handler("Apple", serial, ...)` so the user solves the CAPTCHA in Edge.
  4. On `CaptchaAction.SKIP` -> return `CAPTCHA SKIPPED`.
  5. On `CaptchaAction.CONTINUE` -> if the user already submitted and reached `/coverage` or `/error`, parse immediately; otherwise click `button.sign-in-button[type="submit"]` if enabled and await `/api/v1/captchaValidate` or navigation. If CAPTCHA was incorrect (`INLINE` error), re-prompt cleanly via `captcha_handler`.
- **Start Date Rule:** Apple Check Coverage typically displays only coverage/expiration end date (`Expiration Date` / `Expires` / purchase validation without start date). When only an end date is found, return `OK` with blank `Warranty Start` and `Error = "start date not shown by vendor"`. Never invent dates.
