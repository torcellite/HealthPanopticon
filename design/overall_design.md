# Personal Health & Body Measurement Analytics App

## **Goal**
Establish a zero-cost, privacy-focused, and low-friction pipeline to aggregate daily nutrition (calories, protein), daily recovery (sleep duration), strength training metrics (volume, RPE), and low-frequency outcomes (monthly tape body measurements). The system enables cross-timescale analysis to identify how 2-to-4 week rolling input windows directly drive monthly physical changes.

---

## **Design Options**

### **Option A: iOS Shortcuts + iCloud CSV + Local SQLite DB & Streamlit Dashboard**
* **Data Flow (Unified Ingestion Engine):** Option A and Option B are merged into a single unified Data Ingestion Engine. The mode of data accrual is dynamically determined by inspecting the designated iCloud directory: if `daily_health.csv` exists in the watch folder, the engine reads incremented daily CSV rows; if `export.xml` is detected in the folder, it automatically triggers the memory-efficient streaming XML parser (`xml.etree.ElementTree.iterparse()`). Python ingests either source alongside Google Sheets strength/tape logs into a local SQLite database (`health.db`).
  * **Programmatic Setup & Organization Instructions:** Since iOS Shortcuts cannot be dynamically or programmatically generated or installed via external CLI or scripts due to Apple's sandboxing, follow these step-by-step setup instructions:
    1. **Create iCloud Directory:** Create `iCloud Drive/Shortcuts/HealthLogs/daily_health.csv` initialized with header `date,calories_kcal,protein_g,sleep_hours`.
    2. **Build Single Master Shortcut:** In the iOS Shortcuts app, create a single shortcut titled "Log Daily Health". Set the target date to Current Date - 1 Day (formatted `yyyy-MM-dd`), query HealthKit for Dietary Energy and Protein samples, query Sleep samples (filtering out In Bed and Awake states), calculate sleep hours, and format/append the values as a single CSV line.
    3. **Group in Library Folder:** Move "Log Daily Health" into a dedicated "Health Analytics" shortcut folder inside the Shortcuts library to prevent main library clutter.
    4. **Set Daily Automation Trigger:** In the Automation tab, create a single "Time of Day" trigger (e.g. 7:30 AM daily), configured to "Run Immediately" without asking, invoking the master shortcut.
  * **iCloud Drive Data Access & Browser/OAuth Evaluation:**
    * **Local Execution:** Trivial on macOS, Windows, and Linux by directly referencing the OS-level iCloud sync directory path in Python.
    * **Hosted Execution / Browser OAuth:** Apple does NOT provide a standard web OAuth API for user iCloud Drive access without Apple Developer enrollment (CloudKit JS / iCloud Web Services). Hosted Python scripts cannot simply pop up a standard OAuth browser login to pull user files from iCloud Drive. For hosted/remote setups, options are: (a) using third-party auto-export webhooks (e.g. HealthAutoExport to a REST endpoint), (b) running a local lightweight daemon that syncs the local iCloud folder files to the hosted DB/S3, or (c) using PyiCloud (an unofficial Web API requiring manual 2FA session handling).
  * **Google Drive Alternative (Simplified Export Target):**
    * **Native iOS Shortcuts Integration vs. Web API:** iOS Shortcuts supports built-in actions for Google Drive (via native iOS app integrations and file pickers), allowing automated saving directly to a specified Google Drive folder. Unlike iCloud Drive, Google Drive provides standard OAuth 2.0 and Service Account APIs (`google-api-python-client`), allowing hosted Python scripts on platforms like AWS, GCP, or Vercel to seamlessly access exported data.
    * **Architecture Impact:** Exporting to Google Drive bypasses Apple's OAuth limitations for iCloud Drive, eliminating the need for third-party webhooks or local sync daemons in hosted environments. For local setups, Google Drive desktop sync functions identically to iCloud Drive sync.
* **Visualization & AI:** A local Streamlit interface connected to a local LLM (via Ollama) executes Text-to-SQL queries and dynamically renders multi-panel Plotly charts while caching frequent SQL queries.
  * **Pattern Matching & LLM Materialization Architecture:** Rather than relying solely on generic Streamlit key-value caching, LLM inputs and outputs are explicitly materialized. Generated SQL queries, prompt templates, schema contexts, and executed Plotly JSON configurations are persisted into a dedicated SQLite table (`llm_query_patterns`). An LLM system prompt preamble is constructed containing a summary of these previously executed query patterns. When a user submits a prompt, the preamble instructs the LLM to evaluate if the new query matches an existing pattern; if so, it reuses the materialized pattern directly, bypassing full SQL synthesis and reducing latency/inference costs.

### **Option C: Standalone iOS App (Native Swift & HealthKit Framework) [Avoided]**
* **Status:** Avoided due to significant tradeoffs, specifically high upfront setup time (multiple weeks) and ongoing maintenance costs (Xcode/iOS updates, HealthKit permission edge cases, background delivery reliability, and App Store review overhead).
* **Data Flow:** A native Swift iOS application reads directly from HealthKit via the local HealthKit SDK, syncs monthly tape measurements locally or via iCloud/CoreData, and calculates internal rolling averages directly on-device.
* **Visualization:** Native SwiftUI Charts displaying stacked time series and period-over-period delta checks without requiring local desktop servers or command-line execution.

---

## **Tradeoffs between Options**

| Dimension | Option A: iOS Shortcuts + CSV + Streamlit | Option B: Python Streaming XML Parser | Option C: Native iOS App (SwiftUI) |
| :--- | :--- | :--- | :--- |
| **Setup Effort** | Low (~1-2 hours) | Low (~2-3 hours) | High (Multiple weeks of active development) |
| **Ongoing Friction** | Zero manual taps (Automated background run) | High (Requires manual Export All Health Data taps) | Zero manual taps (Direct background read) |
| **Dollar Cost** | $0 | $0 | $99/yr for Apple Developer Account (if publishing) |
| **Privacy & Security** | 100% On-device / Local disk | 100% On-device / Local disk | 100% On-device / Encrypted iCloud |
| **Customizability** | High (Streamlit + Local LLM Text-to-SQL) | High (Raw Python data science stack) | Moderate (Constrained by mobile UI & Swift libraries) |

---

## **Related Documents**
* [v0 System Architecture](./v0_system_architecture.md)
