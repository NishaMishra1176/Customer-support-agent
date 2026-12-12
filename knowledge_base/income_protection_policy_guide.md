# Income Protection & Micro-Insurance Platform — Official Policy & Customer Support Guide

**Document ID:** IPMP-POL-2026-V1  
**Platform:** Income Protection and Micro-Insurance Platform  
**Regulatory Alignment:** IRDAI Micro-Insurance Guidelines & Digital Personal Data Protection (DPDP) Act  
**Last Updated:** 2026-12-11  

---

## Clause 1: Platform Overview & Eligibility Criteria

### Clause 1.1: Purpose of Income Protection Micro-Insurance
The Income Protection and Micro-Insurance Platform provides affordable, short-term financial protection for salaried corporate/IT employees, freelancers, and gig workers against unexpected involuntary job loss. Unlike traditional health or life insurance, this coverage provides a fixed monthly survival benefit (typically for up to 3 months, or up to 6 months on eligible family plans) to help pay house rent, home/car loan EMIs, children's school fees, utility bills, and essential household expenses while searching for new employment.

### Clause 1.2: Member Registration & KYC Requirements
To enroll in a policy, an applicant must register an account with:
- Full legal name
- Unique corporate or personal email address
- Mobile phone number
- Declared monthly salary or regular monthly income proof (for parametric eligibility checks)
- Current employer organization (for salaried plans)

### Clause 1.3: Employment Tenure Eligibility
For standard salaried involuntary layoff coverage (Bronze, Silver, and Gold tiers), the policyholder must have at least **6 months of continuous employment** with their current employer at the time of policy subscription and claim verification. Applications or subscriptions that do not meet the minimum tenure threshold (> 6 months) are ineligible (`HTTP 400 Bad Request - TenureIneligible`).

---

## Clause 2: Policy Plans, Premiums & Benefit Tiers

### Clause 2.1: Standard Parametric Income Protection Tiers
The platform offers three core parametric protection tiers with a **maximum payout duration of 3 months** per covered layoff event:
- **Bronze Tier:** Monthly premium **₹499/month** | Monthly income replacement benefit **₹25,000/month** | Maximum total payout **₹75,000** (3 months).
- **Silver Tier:** Monthly premium **₹999/month** | Monthly income replacement benefit **₹50,000/month** | Maximum total payout **₹1,50,000** (3 months).
- **Gold Tier:** Monthly premium **₹1,499/month** | Monthly income replacement benefit **₹75,000/month** | Maximum total payout **₹2,25,000** (3 months).

### Clause 2.2: Specialized Micro-Shield Catalog Plans
Depending on work profile, members may also subscribe to specialized catalog plans:
- **Gig Worker Essential Income Shield:** **₹299/month** premium | **₹15,000/month** benefit | **3 months** duration | Eligibility: Ages 18–65, active gig/delivery worker with minimum 3 months platform history | 30-day waiting period and grace period.
- **Comprehensive Family Income Protection:** **₹599/month** premium | **₹30,000/month** benefit | **6 months** duration | Eligibility: Ages 21–60, salaried or self-employed with proof of regular monthly income | 30-day waiting period and grace period.
- **Seasonal Worker Micro-Shield:** **₹199/month** premium | **₹10,000/month** benefit | **2 months** duration.
- **Freelance Health & Income Shield:** **₹349/month** premium | **₹20,000/month** benefit | **3 months** duration.

### Clause 2.3: Policy Status Lifecycle
Every subscribed policy receives a unique Policy UUID and maintains one of three statuses:
- **ACTIVE:** Premiums are current and coverage is active (subject to waiting period completion for claims).
- **PENDING:** Policy inception or payment confirmation is awaiting final verification.
- **LAPSED:** Monthly premiums remained unpaid beyond the grace period; claims cannot be filed under a lapsed policy.

---

## Clause 3: Waiting Period & Grace Period Rules

### Clause 3.1: 90-Day Contractual Waiting Period
Standard parametric tiers (Bronze, Silver, Gold) enforce a strict **90-calendar-day contractual waiting period** (`waiting_end_date = inception_date + 90 days`) from policy inception before any severance claim can be submitted. This prevents moral hazard and pre-planned claim fraud.

### Clause 3.2: Specialized Plan 30-Day Waiting Period & Grace Period
Specialized catalog plans that explicitly state a **30-day waiting period and 30-day grace period** (such as Gig Worker Essential Income Shield and Comprehensive Family Income Protection) follow their plan-specific waiting period schedule.

### Clause 3.3: Claims Filed During Waiting Period
If a policyholder submits a claim while the waiting period is still active (`current_date < waiting_end_date`), the system automatically declines the claim submission (`HTTP 403 Forbidden - WaitingPeriodActive`).

### Clause 3.4: Missed Premium Grace Period
Members have a **30-day grace period** after a missed monthly billing date to settle their premium before the policy transitions to `LAPSED` status.

---

## Clause 4: Covered Events & Policy Exclusions

### Clause 4.1: Covered Involuntary Separation Grounds
Benefits are payable only when job loss is **genuinely involuntary** (`INVOLUNTARY_LAYOFF`), including:
- Corporate restructuring or organizational downsizing
- Division or department shutdown / closure
- Headcount reduction or role redundancy
- Involuntary contract termination caused by client project downsizing

### Clause 4.2: Explicit Exclusions (Not Covered)
No benefit payout is approved under any of the following conditions:
- **Voluntary Resignation (`VOLUNTARY_RESIGNATION`):** Quitting voluntarily or initiating a mutual separation without employer-driven redundancy.
- **Disciplinary Misconduct:** Termination for cause, policy violation, workplace misconduct, or fraud.
- **Normal Retirement or Known Contract End:** Planned retirement or natural completion of a fixed-term contract.
- **Fraudulent or Duplicate Documentation:** Uploading altered, forged, unreadable, or previously submitted termination letters (blocked via SHA-256 file hash deduplication).
- **Pre-Inception / Waiting Period Layoffs:** Job loss occurring prior to policy inception or before the contractual waiting period ends.
- **Non-Insurance Services:** Resume writing, job placement portals, or interview coaching are explicitly out of scope.

---

## Clause 5: Billing, Payments & Financial Ledger Safeguards

### Clause 5.1: Supported Payment Methods
Monthly premiums are collected digitally via Razorpay Checkout supporting:
- **UPI & Dynamic UPI QR Codes:** Google Pay, PhonePe, Paytm, CRED, and standard UPI apps.
- **Credit & Debit Cards:** Protected with RBI-compliant tokenization (no plaintext card storage) and 3D-Secure OTP two-factor authentication.
- **Netbanking & Digital Wallets:** Instant authorization with cryptographic HMAC-SHA256 webhook verification.

### Clause 5.2: Duplicate Payment Prevention (Idempotency)
Every recurring premium deduction and payment request carries a unique UUID `X-Idempotency-Key` backed by a 120-second distributed lock. If a network retry or double-click occurs, the system returns the original receipt and guarantees the customer is never charged twice.

### Clause 5.3: Double-Entry Ledger Auditability
All financial transactions (premium collections and claim payouts) are recorded in an immutable, append-only double-entry accounting ledger enforcing `Sum(Debits) == Sum(Credits)`. Unbalanced transactions are automatically rolled back.

---

## Clause 6: 7-Step Severance Claim Filing & Review Process

### Clause 6.1: Required Claim Information & Evidence
To file an income protection claim, an insured member (`ROLE_POLICYHOLDER`) must:
1. Select their **ACTIVE** policy plan.
2. Enter the **claim amount** (up to the policy's monthly benefit ceiling).
3. Specify the **incident / separation date** (must be after the waiting period end date).
4. Select the **separation reason category** (e.g., *Corporate Restructuring / Downsizing*).
5. Provide a brief **statement of circumstances** (employer name, department, and layoff details).
6. Upload their official **termination or relieving letter** in **PDF or PNG** format.

### Clause 6.2: Automated Pre-Screening Pipeline
Upon upload, the Claims & AI subsystem executes automated verification before assessor review:
1. **SHA-256 Deduplication:** Computes a SHA-256 cryptographic hash of the uploaded document; identical files submitted previously are rejected (`HTTP 409 Conflict - DuplicateDocumentHash`).
2. **Active Policy & Waiting Period Check:** Confirms policy is `ACTIVE` and waiting period has elapsed.
3. **Document Text Extraction (OCR):** Extracts employer details, separation date, and termination wording from the uploaded letter.
4. **Separation Taxonomy Classification:** Flags keywords as `INVOLUNTARY_LAYOFF` vs `VOLUNTARY_RESIGNATION`.
5. **RAG Clause Matching:** Retrieves relevant policy clauses so the claims assessor can verify eligibility evidence quickly.

### Clause 6.3: Claim Statuses & Human Assessor Decision
- Initial status upon submission is **`SUBMITTED`**, advancing to **`IN_REVIEW`** after automated OCR and RAG pre-screening.
- Final adjudication is **always performed by an authorized human Claims Assessor** (`ROLE_CLAIMS_ASSESSOR`), who updates the status to:
  - **`APPROVED`**: Claim validated; triggers benefit disbursement and member notification.
  - **`REJECTED`**: Claim ineligible (e.g., voluntary resignation, disciplinary misconduct, or invalid proof).
  - **`QUERIED`**: Additional clarification or a clearer relieving letter is requested from the member.
- **Target Review SLA:** Under **48 hours** (compared to 30–60 days in traditional manual insurance workflows).

---

## Clause 7: Security, Notifications & AI Assistant Governance

### Clause 7.1: Multi-Channel Member Notifications
Members receive automated real-time alerts via **HTML Email**, **SMS**, and **In-App Notifications** for:
- Account registration welcome confirmation
- Policy inception and activation (`policy.incepted`)
- Monthly premium payment receipts (`premium.collected`)
- Claim submission confirmation (`claim.submitted`) and adjudication outcomes (`claim.adjudicated`)
- Benefit payout disbursement (`payout.disbursed`)

### Clause 7.2: Security & Privacy Standards
- **Password Protection:** Salted BCrypt hashing (work factor 12 / 4,096 rounds); plaintext passwords are never stored or logged.
- **Session Security:** Stateless HMAC-SHA256 JWT Bearer tokens with a 60-minute expiration window.
- **Data Privacy:** Follows India's Digital Personal Data Protection (DPDP) Act and IRDAI guidelines.

### Clause 7.3: AI Assistant Advisory Boundary
The 24/7 AI Customer Support Assistant is strictly **advisory** and grounded in verified policy clauses. It explains coverage tiers, waiting periods, exclusions, billing safeguards, and claim steps using explicit clause citations (for example, `[Clause 3.1]`), and declines to invent rules outside official policy documents. The AI assistant never autonomously approves or rejects a claim—human assessors hold final decision authority.
