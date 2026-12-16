# LOWKEY — Zero-Trust Dynamic Behavioural Authentication Framework

LOWKEY is an Android research prototype that explores continuous behavioural authentication using interaction and motion signals. It collects selected behavioural events while monitoring is enabled, converts them into time-windowed features, and evaluates them with machine-learning models.

> **Project status:** Active academic research prototype. The current system is not production-ready and has not demonstrated reliable unknown-impostor detection. Results below are experimental results on the collected development datasets; they should not be interpreted as production security accuracy.

## 1. Project Overview

LOWKEY combines three main components:

1. **Android data collection:** Accelerometer readings and passive `AccessibilityService` interaction events (`TYPE_VIEW_CLICKED` → `TAP`, `TYPE_VIEW_LONG_CLICKED` → `LONG_PRESS`, and `TYPE_VIEW_SCROLLED` → `SCROLL`) are collected while monitoring is enabled and the required Android permissions and services are active. Event availability depends on each application's accessibility support.
2. **Behavioural feature engineering and model development:** Collected data is cleaned and transformed into time-windowed features for training and offline evaluation.
3. **On-device inference:** The Android app contains an ONNX inference path for the current owner-baseline Isolation Forest model.

The research goal is to assess whether behavioural interaction and motion patterns can help distinguish the device owner from another user during an active session.

## 2. Current Android Implementation

- Login, signup, dashboard and profile flows.
- Monitoring can be switched ON/OFF by the user.
- Accelerometer readings are collected by the monitoring service and written to `accelerometer_data.csv` in the app's private files directory.
- The `AccessibilityService` (`TapMonitoringService`) does not configure an explicit package-name allowlist (`packageNames = null`) and records supported accessibility interaction events into the local SQLite database `lowkey_taps.db` when monitoring is ON:
    - `TYPE_VIEW_CLICKED` → `TAP`
    - `TYPE_VIEW_LONG_CLICKED` → `LONG_PRESS`
    - `TYPE_VIEW_SCROLLED` → `SCROLL`
- Event capture relies solely on passive `AccessibilityService` callbacks (without touchscreen interception), so actual event availability depends on application accessibility support and Android platform restrictions.
- Behaviour is processed in 10-second windows.
- A window is eligible for inference only when it has at least 30 accelerometer samples and at least one tap or scroll event.
- The current Model B feature vector contains seven features:
    1. `tap_count`
    2. `scroll_count`
    3. `magnitude_mean`
    4. `magnitude_std`
    5. `magnitude_min`
    6. `magnitude_max`
    7. `magnitude_rms`
- `LowkeyOnnxEngine.kt` loads the compact ONNX model and its matching metadata.
- Inference diagnostics include window information, anomaly score, threshold and anomaly decision in Logcat.

### Current inference decision

For the integrated Isolation Forest:

- `score < threshold` → anomalous
- `score >= threshold` → not anomalous

The current threshold recorded for the integrated Model B artifact is `-0.519905614103085`.

**Important implementation boundary:** The Android app has an ONNX inference path, but complete end-to-end automatic authentication/protection behaviour has not yet been verified. Inference logging should not be described as a fully validated automatic blocking or authentication system. The protection overlay remains a prototype; its button is not a substitute for real PIN or biometric authentication.

## 3. Model Experiments and Results

The following table consolidates the model experiments completed so far. Results are reported using the recorded evaluation metrics. “Detection” is the fraction of impostor windows flagged; “FAR” is the fraction of impostor windows accepted. Owner FRR is the fraction of genuine-owner holdout windows incorrectly flagged as anomalous.

### 3.1 Results summary

| Experiment | Approach | Owner holdout FRR | Impostor result recorded | Other recorded metrics | Conclusion |
|---|---|---:|---|---|---|
| **Model B — Isolation Forest** | Unsupervised owner-baseline anomaly detection; 7 features; StandardScaler; 300 trees | **5.06%** (57/1,127) | P01/older friend: **0/41 detected** (0% detection; 100% FAR). P02/newer friend: **2/46 detected** (4.35% detection; 95.65% FAR). | Threshold: `-0.519905614103085` | Integrated baseline model. Impostor detection is inadequate. |
| **Enhanced One-Class SVM** | RBF One-Class SVM using enhanced 18-feature representation | **4.97%** | P01: **2/41 detected** (4.88%; 95.12% FAR). P02: **2/46 detected** (4.35%; 95.65% FAR). | No meaningful improvement over the Isolation Forest on the newer friend test. | Not selected for Android integration. |
| **Supervised Random Forest** | Supervised genuine/impostor classifier; 19 features; trained with owner data and P01 impostor windows | **1.24%** | P02: **7/46 detected** (15.22% detection; 84.78% FAR). | ROC-AUC **0.8064**; balanced accuracy **56.99%**. | Stronger experimental candidate than the baseline, but most impostor windows were still accepted. |
| **Touch + Motion Fusion** | Separate supervised touch and motion branches with score fusion | **1.24%** | P02: **7/46 detected** (15.22% detection; 84.78% FAR). | Fused ROC-AUC **0.8077**; touch ROC-AUC **0.6808**; motion ROC-AUC **0.7756**. | Fusion did not provide a practical detection improvement over the supervised Random Forest result. |
| **DTW** | Dynamic Time Warping / event-sequence comparison | **5.51%** | P01 and P02 combined: **14/314 impostor windows flagged** (4.46% detection; 95.54% FAR). | ROC-AUC **0.4825**. | Did not separate owner and impostor sequences reliably. Its sequence-overlap evaluation is not directly comparable to the window-classifier results. |
| **Supervised RBF SVM** | Supervised RBF SVM using the enhanced 18-feature representation | **2.22%** | P02: **8/46 detected** (17.39% detection; 82.61% FAR). | ROC-AUC **0.6742**; balanced accuracy **57.59%**. | Highest recorded P02 detection among these listed window experiments, but FAR remains very high and ROC-AUC is lower than the Random Forest/fusion results. Not integrated. |

**Metric note:** Overall classification accuracy was not recorded consistently for every experiment, so it is intentionally not presented as a common “accuracy” column. For this imbalanced authentication problem, owner FRR, impostor detection rate, impostor FAR, ROC-AUC and balanced accuracy are more informative when available. Results from different evaluation protocols (especially DTW sequence evaluation versus window-level classification) should not be compared as if they were identical tests.

### 3.2 Dataset and evaluation details

- **Owner dataset:** The recorded Model B audit contained 24,823 raw windows, of which 2,596 were eligible for the seven-feature pipeline.
- **Model B split:** 1,159 training windows, 310 validation windows and 1,127 holdout windows.
- **Model B threshold:** Calibrated using the owner validation scores; the recorded threshold is `-0.519905614103085`.
- **Owner holdout result:** 57 of 1,127 windows were rejected as anomalous (FRR 5.06%).
- **P01:** Earlier friend/impostor collection; the original Model B friend test had 41 windows.
- **P02:** A separate, newer friend/impostor collection; the original Model B friend test had 46 windows.
- The supervised Random Forest and fusion experiments used P01 impostor windows during training and evaluated against P02 as the newer friend set.
- P02 has already been used in the experiments above. It must not be described as a completely untouched final test set for a redesigned model.
- Window-level results from the same person/session are not a substitute for person-independent validation. Future evaluation should separate participants and sessions to reduce leakage and test generalisation to unseen people.

### 3.3 Feature engineering and model verification

- The enhanced feature-engineering pipeline generates a 22-feature representation for offline experiments.
- The enhanced-feature audit recorded 2,596 eligible owner rows and retained the same chronological split counts: 1,159 train, 310 validation and 1,127 holdout.
- The enhanced-feature audit checked the feature structure and data split; it does not itself demonstrate successful impostor recognition.
- The compact ONNX conversion was checked against Python inference. The recorded maximum Python-to-ONNX score difference was approximately `4.9e-08`.
- Numerical agreement between Python and ONNX verifies conversion consistency for the tested inputs; it does not establish authentication accuracy.

### 3.4 Overall research conclusion so far

No tested approach has yet achieved satisfactory unknown-impostor detection while maintaining an acceptable genuine-owner rejection rate.

- The integrated Isolation Forest is retained as the current Android inference baseline, not because it solves impostor detection.
- Random Forest and touch/motion fusion produced the strongest ROC-AUC results in the recorded supervised experiments, but each detected only 7 of 46 P02 windows.
- Supervised RBF SVM detected 8 of 46 P02 windows, but its ROC-AUC was lower and its FAR remained 82.61%.
- The enhanced One-Class SVM and DTW experiments did not provide a reliable solution.
- More diverse participant data is needed before selecting a new model or claiming generalisation.

## 4. Current Data Collection Status

### Participants

| Participant | Role in experiments | Status |
|---|---|---|
| Owner | Genuine-user training, validation and holdout data | Existing dataset collected and used in model experiments |
| P01 | First friend/impostor participant | Existing data used in earlier evaluation and supervised training experiments |
| P02 | Second, distinct friend/impostor participant | Existing data used as a newer evaluation set in the recorded experiments |
| P03 | Additional impostor participant | Session 1 raw export copied locally; extraction and validation still pending |
| P04 | Planned additional impostor participant | Not collected yet |
| P05 | Planned additional impostor participant | Not collected yet |

### P03 — Session 1

- Collected on **8 December 2026** using the Samsung Galaxy M15 test device.
- Monitoring was enabled and Logcat confirmed the accelerometer listener and tap monitoring service were active.
- Session began at approximately **15:16 IST** and ended at **15:28:27 IST** (approximately 12 minutes).
- Monitoring was turned OFF after the session.
- The following raw files were copied from the app's private storage into `impostor_dataset/P03/session_1/raw/`:
    - `accelerometer_data_full.csv`
    - `lowkey_taps.db`
- The copied files have not yet been filtered to the P03 session interval, parsed, checked for event counts, or converted into feature windows.
- The SQLite database still needs to be inspected locally. At the time of collection, `sqlite3` was not available in the phone's `run-as` environment or in the user's Git Bash PATH; Python setup was pending.
- **P03 Session 1 is collected but not yet processed or included in model evaluation.**

### Next data-collection and evaluation steps

1. Set up Python and inspect the copied SQLite database.
2. Extract only the records that fall within the P03 Session 1 time interval.
3. Validate timestamps, tap/scroll counts, accelerometer sample counts and data integrity.
4. Generate the same feature representation used by the existing experiments.
5. Collect additional sessions and participants (P03 repeat session, P04 and P05 where possible).
6. Keep at least one newly collected participant completely separate as an unseen-person final test for a redesigned model.
7. Re-evaluate shortlisted approaches with participant-separated and session-separated splits before considering Android integration.

Raw participant recordings are private research data and are intentionally excluded from Git.

## 5. Architecture

```text
User enables monitoring
        |
        +--> Accelerometer Collector
        |       |
        |       +--> Accelerometer CSV
        |
        +--> Accessibility Service
                |
                +--> TAP / LONG_PRESS / SCROLL Events
                         |
                         +--> SQLite Database

Accelerometer Records + TAP/SCROLL Events
        |
        v
BehaviourWindowProcessor
        |
        +--> 10-second windows
        +--> Eligibility checks
        +--> Seven Model B features
        |
        v
LowkeyOnnxEngine
        |
        +--> StandardScaler parameters from metadata
        +--> ONNX Isolation Forest inference
        +--> Anomaly score and threshold comparison
        |
        v
Logcat diagnostics
(Current inference integration)
```

## 6. Repository Structure

Key tracked research and application files include:

```text
Lowkey/
|
|-- app/
|   `-- src/
|       |-- main/
|       |   |-- java/com/example/lowkey/
|       |   |   |-- accelerometer/
|       |   |   |-- ml/
|       |   |   |-- security/
|       |   |   `-- tap/
|       |   `-- assets/
|       |       `-- Local ONNX model assets (not committed)
|       `-- androidTest/
|
|-- train_model_b.py
|-- convert_model_b.py
|-- convert_model_b_compact.py
|-- score_friend_model_b.py
|-- audit_model_b_training_ranges.py
|-- audit_model_b_validation_scores.py
|-- feature_engineering.py
|-- enhanced_feature_engineering.py
|-- audit_enhanced_features.py
|-- train_model_b_ocsvm_enhanced.py
|-- train_model_b_random_forest.py
|-- train_model_b_supervised_svm.py          (local experiment, if present)
|-- train_model_b_multimodal_fusion.py       (local experiment, if present)
|-- train_model_b_dtw.py                     (local experiment, if present)
`-- README.md
```

The supervised SVM, multimodal fusion and DTW scripts were part of the local experimentation history; verify whether they are present in the current checkout before relying on the example paths above. Private datasets and generated model assets are not committed.

## 7. Requirements

- Android Studio with a compatible Android Gradle Plugin and JDK setup. The Android Studio embedded JDK is recommended.
- Android SDK installed through Android Studio.
- A physical Android device with an accelerometer for behavioural collection and on-device testing.
- Python 3 and the packages required by the data preparation, training and conversion scripts.

The Android project uses Kotlin, AndroidX, SQLite and ONNX Runtime for Android.

## 8. Build and Test the Android App

1. Clone the repository.
2. Open the project in Android Studio.
3. Allow Gradle Sync to complete.
4. Supply the required local ONNX model assets (see below).
5. Select the `app` run configuration.
6. Build and run on a connected Android device.

### Build on Windows PowerShell

```powershell
.\gradlew.bat assembleDebug
```

### Build on macOS, Linux or Git Bash

```bash
./gradlew assembleDebug
```

### Run Android instrumentation tests on Windows

```powershell
.\gradlew.bat connectedDebugAndroidTest
```

### Run Android instrumentation tests on macOS, Linux or Git Bash

```bash
./gradlew connectedDebugAndroidTest
```

The ONNX instrumentation test is an on-device inference smoke test: it checks model loading and a sample inference result. It is **not** a complete behavioural-authentication accuracy evaluation.

### Observed interaction recording check (Samsung Galaxy M15)

Manual on-device checks on the Samsung Galaxy M15 test device verified that supported `AccessibilityService` interactions inside apps are recorded in `lowkey_taps.db` as `TAP` (`TYPE_VIEW_CLICKED`), `LONG_PRESS` (`TYPE_VIEW_LONG_CLICKED`), and `SCROLL` (`TYPE_VIEW_SCROLLED`) rows while monitoring is ON. The service checks the monitoring state before saving events, though OFF-state runtime behaviour has not been separately tested in this check.

These observations reflect supported accessibility UI events only and **do not** constitute complete physical-touch coverage (for example, individual soft-keyboard key presses and custom non-accessible touch surfaces are not captured as `TAP` records).

## 9. Local Model Assets

The public repository intentionally excludes personalized model binaries and metadata. The following files must be supplied locally for the current on-device inference path:

```text
app/src/main/assets/
|-- lowkey_model_b_compact.onnx
`-- lowkey_model_b_onnx_metadata.json
```

To generate compatible assets:

1. Prepare an authorized behavioural dataset.
2. Generate the required feature CSV.
3. Train Model B.
4. Convert the trained model to ONNX.
5. Generate and verify matching ONNX metadata.
6. Place both files in `app/src/main/assets/`.

Expected feature file:

```text
LOWKEY_PROCESSED/features/lowkey_ml_features.csv
```

### Current Model B training and conversion commands

```bash
python train_model_b.py
python convert_model_b.py
python convert_model_b_compact.py
```

The metadata must match the exact ONNX model and contain the expected seven-feature order, StandardScaler means and scales, anomaly threshold and minimum accelerometer sample count. Do not combine an ONNX model with metadata from a different training run.

Without these local assets, the Android source can be inspected and the project may compile, but `LowkeyOnnxEngine` cannot initialize for inference. The ONNX instrumentation test also requires these assets.

## 10. Privacy and Data Handling

Behavioural interaction and motion traces can be sensitive. LOWKEY excludes the following from the public repository:

- Raw behavioural recordings
- Processed personal datasets
- SQLite database exports
- Training and evaluation CSV files
- Personalized ONNX model binaries
- Personalized model metadata

Guidelines:

- Keep raw recordings and processed behavioural datasets in restricted local storage.
- Collect another person's data only with their informed permission.
- Do not commit another person's behavioural data.
- Do not publish logs containing identifiable activity.
- Do not upload personalized model binaries or metadata to the public repository.
- Enable monitoring and accessibility collection only with the device user's knowledge and consent.
- Review `git status` before every commit.

### Interaction Recording Privacy and Limitations

- **No typed content or credentials:** LOWKEY does not subscribe to text-change events and never collects typed characters, passwords, PINs, or text-field contents.
- **Third-party keyboard visibility:** Individual key presses from third-party soft keyboards (such as Gboard or Samsung Keyboard) are not reliably exposed through public `AccessibilityService` APIs and are not fabricated from text changes.
- **Unavailable raw touch metrics:** Public `AccessibilityService` click and long-click events do not provide physical touchscreen coordinates or press duration (`x_position`, `y_position`, and `duration_ms` remain `null` rather than using synthetic node-center values or disruptive touch interception).
- **Incomplete physical-touch coverage:** Because capture depends on application accessibility support and avoids touchscreen interception, LOWKEY cannot guarantee recording every physical touchscreen tap.

The `.gitignore` contains exclusions for local datasets, CSV/DB exports, processed data and personalized ONNX assets.

## 11. Development Status

| Area | Current status |
|---|---|
| Android monitoring ON/OFF | Implemented |
| Accelerometer collection | Implemented; P03 raw export copied |
| Accessibility TAP/LONG_PRESS/SCROLL collection | Implemented via passive `AccessibilityService`; P03 database export copied |
| 10-second window processing | Implemented |
| Seven-feature Model B pipeline | Implemented |
| Isolation Forest training and ONNX conversion | Completed for current baseline |
| Python-to-ONNX numerical comparison | Completed; max difference approx. `4.9e-08` |
| Enhanced 22-feature engineering/audit | Completed for offline experiments |
| One-Class SVM, Random Forest, fusion, supervised RBF SVM and DTW experiments | Run offline; results summarized above |
| P03 Session 1 extraction and validation | Pending |
| More diverse impostor collection (P03 repeat, P04, P05) | Pending |
| Person-independent final evaluation on a newly reserved participant | Pending |
| Selection of a reliable unknown-impostor model | Pending |
| Full automatic authentication/protection end-to-end validation | Pending |

## 12. Disclaimer

LOWKEY is intended for academic research and experimentation. Behavioural signals are probabilistic and may vary with device orientation, applications, tasks, accessibility-event availability and collection conditions.

The current prototype has not been demonstrated to reliably distinguish arbitrary users. Do not rely on LOWKEY as the sole mechanism for protecting a device, account or sensitive information.
