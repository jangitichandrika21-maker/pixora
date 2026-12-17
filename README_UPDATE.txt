Pixora - CUSTOMER + PHOTOGRAPHER ACCOUNT UPDATE

FEATURES
- Customer: separate login and registration, customer dashboard, photographer discovery and booking.
- Photographer: separate login and registration entry points.
- New photographer registration has two steps: (1) name, email and password; (2) bio, phone, location and specialization.
- Existing six demo photographer logins remain supported with their original shared demo password.
- Registered photographers can edit their name, bio, phone, location and specialization.
- Registered photographers can upload, replace and delete their profile picture. The uploaded picture appears on their public profile and photographer discovery cards.
- Registered photographers can upload and delete individual portfolio images; the gallery uses responsive thumbnails.
- Profile and portfolio image URLs are stored in SQLite and image files are served from the configured upload directory.
- Photographer service prices are saved in SQLite and restored on later dashboard visits, including for the original demo profiles.
- Existing photographer discovery, profile, booking, confirmation, price and availability routes are retained.
- Customer and photographer account details are stored in SQLite; passwords are hashed.

RUN LOCALLY
1. Extract the ZIP.
2. Open a terminal in the Pixora folder.
3. Install: pip install -r requirements.txt
4. Run: python app.py
5. Visit: http://127.0.0.1:5000

EXISTING DEMO PHOTOGRAPHER ACCOUNTS
Password for all six original demo accounts: Capture@123
1. photographer1@Pixora.demo
2. photographer2@Pixora.demo
3. photographer3@Pixora.demo
4. photographer4@Pixora.demo
5. photographer5@Pixora.demo
6. photographer6@Pixora.demo

CUSTOMERS
Register from the Customer option using a unique email and a password of at least 8 characters.

NEW PHOTOGRAPHERS
Choose Photographer Register. Complete the account step, then complete the profile step. After registration, use the same email and password at Photographer Login.

RENDER SETTINGS
- Root Directory: Pixora (if this folder is at the repository root); otherwise leave blank if its contents are at repository root.
- Build Command: pip install -r requirements.txt
- Start Command: gunicorn app:app
- Add SECRET_KEY with a long random value.
- Mount a Render persistent disk at /var/data. Set DATABASE_PATH=/var/data/Pixora.db and UPLOAD_FOLDER=/var/data/uploads. This keeps photographer accounts, profile pictures and portfolio image files across redeploys.
- The app serves uploaded files from /uploads, so UPLOAD_FOLDER can be outside the project static directory. Without a persistent disk (or external object storage), uploaded files and the SQLite database can be lost when the service is redeployed or its instance is replaced.

PROTOTYPE LIMITATIONS
- The six sample photographer listings and their demo password are demonstration data.
- Booking records, booking status, the agreed advance percentage, and calculated advance amount are stored in SQLite and persist across app restarts.
- Photographers can set their own advance percentage from 1% to 100%. The default is 30%. A percentage change applies only to new bookings; existing bookings keep their originally agreed percentage and amount.
- Customer and photographer dashboards show persistent bookings and payment status. Either the booking customer or assigned photographer can cancel; the slot is then released.
- Booking creation reserves the selected slot in the database and creates an Awaiting advance payment booking. Actual payment collection, QR generation, webhook verification, refunds and automatic confirmation are NOT connected yet; connect a payment provider before accepting real payments.
- For a public production service, add CSRF protection, upload size limits and image validation, rate limiting, password recovery, and persistent database-backed bookings/availability/prices.


LATEST UPDATE
- Photographer portfolio images now display as consistent responsive thumbnail cards (3 columns desktop, 2 columns mobile).
- Availability supports a single custom date or selected weekdays repeated between a start and end date with identical times.
- Availability entries are stored in SQLite for demo and registered photographer profiles; booked slots remain unavailable.
- Recurring weekday range is limited to one year to prevent accidental bulk entries.


LATEST PROFILE + PORTFOLIO UPDATE
- Added photographer profile-picture upload, replacement and delete controls in the photographer dashboard.
- The actual uploaded profile picture is displayed on the photographer public profile and customer discovery cards. Profiles without a picture show an initial placeholder rather than a stock portrait.
- Portfolio uploads, replacement-independent individual deletion and responsive gallery display are supported.
- Both profile and portfolio images use unique filenames and an environment-configurable upload directory.
- For Render persistence, mount a disk at /var/data and configure DATABASE_PATH=/var/data/Pixora.db and UPLOAD_FOLDER=/var/data/uploads.
- Image uploads are limited to 8 MB and accepted extensions are JPG, JPEG, PNG, WEBP and GIF.


LATEST BOOKING + ADVANCE PAYMENT UPDATE
- Added a per-photographer advance-payment setting (1–100%, default 30%) to the photographer dashboard.
- The booking page calculates and displays the advance amount using the selected service price and that photographer's current percentage.
- The booking record stores the total price, percentage and calculated advance amount as a snapshot. Later percentage changes do not alter existing bookings.
- Replaced in-memory bookings with SQLite-backed booking records. Customer and photographer dashboards read bookings from the database.
- Booking status begins as “Awaiting advance payment” and payment status begins as “Pending”. The selected time slot is reserved.
- Customer or assigned photographer can cancel a booking; cancellation releases the slot.
- IMPORTANT: This version does not collect money or verify payments. Do not mark a booking as paid based on a screenshot or the confirmation page. Payment gateway, dynamic QR/UPI flow and server-side payment verification are the next payment integration task.


LATEST PHOTOGRAPHER UPI QR UPDATE
- New photographer registration requires a UPI QR image upload in profile setup.
- UPI QR image is saved per photographer in the configured upload directory and its URL is stored in photographer_accounts.qr_code. Existing SQLite databases are migrated automatically.
- Existing registered photographers can upload or replace their QR code from the dashboard.
- When a customer selects a service, the photographer's QR panel is revealed with the service/advance amount preview. The QR is also shown on the booking confirmation page.
- This is a display-only QR workflow. The website does not verify UPI payments; payment status remains Pending until a proper payment-verification integration is added.


LATEST SECURITY + BOOKING NOTIFICATION UPDATE
- Customer registration requires email OTP verification before the account is created.
- Registered customer login requires password plus email OTP verification.
- Photographer registration requires email OTP verification before profile setup/account creation.
- Registered photographer login requires password plus email OTP verification.
- OTPs are random six-digit codes, expire after 10 minutes, are stored as password hashes, and are limited to five verification attempts.
- OTP delivery requires SMTP environment variables. Configure SMTP_HOST, SMTP_PORT (587), SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM in Render. For Gmail, use an app password, not your normal account password. Without valid SMTP settings, registration/login verification will fail closed rather than silently bypassing 2-step verification.
- The six built-in @Pixora.demo demonstration photographer accounts remain exempt from email OTP because their email addresses are placeholders and cannot receive mail. Remove/disable demo accounts before public production use.
- When a booking request is created, an in-app notification is stored for both customer and photographer with the booking reference, service, date/time, contact details and advance amount. If SMTP is configured, the same notifications are also emailed.
- Since payment verification is not integrated yet, notifications accurately say “Awaiting advance payment”; they do not claim that the booking is payment-confirmed.
- Customer and photographer dashboards display the latest 20 in-app notifications.


LATEST FIX - DECEMBER 14, 2026
- Fixed the site brand/home link so it routes through the role-aware landing route instead of sending every signed-in user to the customer-only discovery page.
- Photographer dashboard now rebuilds the registered photographer's public ID from the authenticated database account ID. This repairs stale/mismatched photographer IDs in existing sessions and prevents the false “Photographer not found” error when the account still exists.
- If the authenticated photographer account genuinely does not exist in the active database, the session is cleared and the user is asked to log in again instead of showing a misleading dashboard error.
- SMTP delivery now supports STARTTLS (port 587) and SSL (port 465), and logs the exact missing environment-variable names or SMTP failure in Render logs.

RENDER EMAIL SETTINGS
For Gmail SMTP, create a Google App Password and set these Render environment variables (never put the password in source code):
  SMTP_HOST=smtp.gmail.com
  SMTP_PORT=587
  SMTP_SECURITY=starttls
  SMTP_USERNAME=your-sender@gmail.com
  SMTP_PASSWORD=your-16-character-google-app-password
  SMTP_FROM=your-sender@gmail.com
After saving variables, manually redeploy/restart the Render service. For SSL instead, use SMTP_PORT=465 and SMTP_SECURITY=ssl. Email OTP cannot be delivered until a valid SMTP provider and credentials are configured.


RESEND EMAIL SETTINGS (UPDATED)
- In Render Environment, set RESEND_API_KEY to your private Resend API key. Do not put it in source code or GitHub.
- Set RESEND_FROM to a sender address verified in your Resend account, for example: Pixora <noreply@your-verified-domain.com>.
- Remove the old SMTP_HOST, SMTP_PORT, SMTP_SECURITY, SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM variables if you are no longer using SMTP.
- Save the environment variables and manually redeploy/restart the Render service.
- The existing six-digit OTP generation, 10-minute expiry, hashed database storage, five-attempt limit and fail-closed behavior are unchanged.
- Resend test sender onboarding@resend.dev is restricted; for real users, verify a domain in Resend and use an allowed sender address in RESEND_FROM.

LATEST UPDATE - OTP TEMPORARILY DISABLED
- Email/SMS OTP has been removed from customer registration, customer login, photographer registration and photographer login for now.
- Customers can register and log in using email and password. Photographer accounts can register, complete their profile and log in using email and password.
- Passwords continue to be stored as secure password hashes.
- The email verification page and OTP generation/verification flow have been removed. OTP can be integrated later using Amazon SNS as planned.
- Booking notification behavior remains separate and unchanged: in-app notifications are created for the customer and photographer; email delivery still depends on the Resend environment variables.


LATEST HOTFIX - EMAIL/SMS DELIVERY PAUSED
- OTP generation and verification remain removed from customer and photographer registration/login.
- Outbound email/SMS delivery is also temporarily disabled, so booking creation will not call SMTP or Resend and will not produce email-delivery errors.
- In-app booking notifications are still saved for both customer and photographer and remain visible in their dashboards.
- Amazon SNS/email delivery can be integrated later.


LATEST UPDATE
- Preserves the current scroll position after dashboard POST actions such as save and delete.
- Calculates live average ratings and review counts from submitted customer feedback for registered photographers.
- Displays submitted customer reviews on the photographer public profile.
- Replaces the photographer dashboard availability text list with responsive date/time cards in a grid.

LATEST DASHBOARD / BOOKING UX UPDATE (2026-12-16)
- Notifications are now filtered by both account email and role. New-booking alerts are sent to the photographer only; customers see their booking in My Bookings and the confirmation page, avoiding a duplicate photographer-facing alert.
- Added per-account archive controls: photographers can remove completed events from their own dashboard, and customers can remove their submitted-feedback event from their own dashboard. These actions do not delete the other account's history or remove the public review.
- Customer booking time selection now uses responsive date/time cards instead of a plain select list, with a selected-slot summary and short booking guidance panels to use the previously empty space.
- Existing databases are migrated automatically with per-account hidden flags; existing bookings and reviews are retained.
- Navigation labels now consistently say “Log out”. Dashboard links remain role-specific. Logout returns to the account-selection/login page by design.

Validation: app.py passed Python bytecode compilation. Full Flask route/browser testing could not be run in this build environment because Flask/Werkzeug dependencies are not installed here; install requirements.txt before running the application.
