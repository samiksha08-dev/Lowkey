# LOWKEY — Zero-Trust Dynamic Behavioural Authentication Framework

LOWKEY is an Android research prototype that explores continuous behavioural authentication using interaction and motion signals. It collects selected behavioural events while monitoring is enabled, converts them into 10-second feature windows, and evaluates those windows with on-device ONNX inference.

> **Project status:** Under active development. LOWKEY is an academic research prototype, not a production security product. For local model provisioning and build instructions, see [MODEL_SETUP.md](MODEL_SETUP.md).

## Overview

The project combines three main components:

1. **Android Data Collection:** Accelerometer readings and accessibility-based `TAP` and `SCROLL` events are collected while monitoring is enabled and the required Android permissions and services are active.
2. **Behavioural Feature Engineering & Model Development:** Collected data is cleaned and converted into 10-second windows for offline training, calibration, and cross-participant evaluation.
3. **On-Device Inference & Screen Protection:** The Android app runs ONNX inference on-device via ONNX Runtime for Android and triggers a lock/blur protection overlay with owner verification (Owner PIN, Fingerprint, or Android Device Lock recovery) when suspicious behaviour is detected.

## Production vs. Experimental Models

LOWKEY maintains two separate ONNX model pipelines in `app/src/main/assets/` (neither model set is committed to Git):

### 1. Production Baseline: Isolation Forest (Model B)

- **Assets:** `lowkey_model_b_compact.onnx` + `lowkey_model_b_onnx_metadata.json`
- **Engine:** `LowkeyOnnxEngine`
- **Architecture:** Unsupervised owner-baseline `IsolationForest` (300 estimators) with `StandardScaler` parameters stored in metadata.
- **Features (7):** `tap_count`, `scroll_count`, `magnitude_mean`, `magnitude_std`, `magnitude_min`, `magnitude_max`, `magnitude_rms`.
- **Decision rule:** `score_samples < anomaly_threshold` indicates anomalous behaviour.
- **Status:** Preserved unchanged as the original baseline reference and verified independently via `LowkeyOnnxEngineInstrumentedTest`.

### 2. Experimental Candidate: Multi-Participant Random Forest

- **Assets:** `lowkey_model_b_rf_multi_participant.onnx` + `lowkey_model_b_rf_onnx_metadata.json`
- **Engine & Feature Pipeline:** `LowkeyRfOnnxEngine`, `EnhancedFeatureCalculator`, and `BehaviourWindowProcessor`
- **Architecture:** Supervised binary `RandomForestClassifier` (500 trees) taking 22 raw `FLOAT32` features (no external scaler) and outputting `impostor_probability`.
- **Features (22):** The 7 basic window features plus 4 tap dynamics, 5 scroll dynamics, and 6 motion dynamics features computed over 10-second windows ($\ge 30$ accelerometer samples and $\ge 1$ tap or scroll event).
- **Decision rule:** `impostor_probability >= impostor_probability_threshold` classifies the window as `SUSPICIOUS`.
- **Live Integration:** Connected through `MonitoringService` and `SecurityManager` (sticky protection state) to activate `ProtectionOverlayService` (`FLAG_BLUR_BEHIND` + obscuring overlay) until the owner verifies via 4-digit Owner PIN (`PinActivity` / `OwnerAuthManager`), enrolled Fingerprint (`BiometricActivity` / `OwnerBiometricActivity`), or Android Device Lock recovery (`BIOMETRIC_STRONG | DEVICE_CREDENTIAL` / `KeyguardManager`).

## Current Implementation & Safeguards

- Monitoring cannot be started unless an Owner PIN is configured in **Profile → PIN**.
- There are no unauthenticated unlock paths on `ProtectionOverlayService`.
- Forgotten app PIN recovery is gated behind successful Android system device authentication (device PIN, pattern, password, or biometric).
- Both production Isolation Forest and experimental Random Forest model binaries/metadata remain excluded from Git.
- Continuous behavioural authentication remains probabilistic and sensitive to task, orientation, and device context; further multi-user physical validation is ongoing.

## Architecture

```text
User enables monitoring (requires Owner PIN + Accessibility + Overlay permissions)
        |
        +--> AccelerometerCollector --------+
        |                                   v
        +--> TapMonitoringService ---> TapDatabaseHelper (SQLite WAL)
                                            |
                                            v
                                  BehaviourWindowProcessor (10s window)
                                            |
                                  EnhancedFeatureCalculator (22 features)
                                            |
                                            v
                                   LowkeyRfOnnxEngine (ONNX Runtime)
                                            |
                                            v
                                     SecurityManager
                                      /           \
                                 GENUINE        SUSPICIOUS
                                (normal)     (sticky protection)
                                                    |
                                                    v
                                         ProtectionOverlayService
                                    (Blur + PIN / Biometric / Device Recovery)
```

*(The production Isolation Forest pipeline in `LowkeyOnnxEngine` remains separate and unmodified alongside its `lowkey_model_b_compact.onnx` asset.)*

## Repository Structure

```text
Lowkey/
|-- app/
|   `-- src/
|       |-- main/
|       |   |-- assets/                         # Private local ONNX assets (NOT committed)
|       |   `-- java/com/example/lowkey/
|       |       |-- accelerometer/              # AccelerometerCollector, MonitoringService
|       |       |-- ml/                         # LowkeyOnnxEngine, LowkeyRfOnnxEngine,
|       |       |                               # EnhancedFeatureCalculator, BehaviourWindowProcessor
|       |       |-- security/                   # SecurityManager, ProtectionOverlayService,
|       |       |                               # OwnerAuthManager, OwnerBiometricActivity
|       |       `-- tap/                        # TapMonitoringService, TapDatabaseHelper
|       |-- test/                               # JVM unit tests
|       `-- androidTest/                        # On-device instrumentation tests
|-- train_model_b.py / convert_model_b*.py      # Production Isolation Forest scripts
|-- train_model_b_multi_participant.py          # Experimental RF training & LOPO evaluation
|-- convert_model_b_rf_to_onnx.py               # Experimental RF ONNX export & parity check
|-- MODEL_SETUP.md                              # Detailed private asset setup & build guide
`-- README.md
```

## Setup and Build

**None of the four ONNX model assets are tracked in Git.** Before building or running inference, obtain the four files privately from the project owner and place them in `app/src/main/assets/` (see [MODEL_SETUP.md](MODEL_SETUP.md) for full details):

- **Production Isolation Forest:** `lowkey_model_b_compact.onnx`, `lowkey_model_b_onnx_metadata.json`
- **Experimental Random Forest:** `lowkey_model_b_rf_multi_participant.onnx`, `lowkey_model_b_rf_onnx_metadata.json`

### Build on Windows PowerShell

```powershell
.\gradlew.bat assembleDebug
```

### Build on macOS, Linux, or Git Bash

```bash
./gradlew assembleDebug
```

### Run Tests

```powershell
# JVM unit tests
.\gradlew.bat testDebugUnitTest

# On-device instrumentation tests (requires physical Android device via USB/ADB)
.\gradlew.bat connectedDebugAndroidTest
```

*(On macOS/Linux/Git Bash, replace `.\gradlew.bat` with `./gradlew`.)*

## Privacy and Data Handling

LOWKEY strictly excludes all private and identifiable artifacts from the public repository via `.gitignore`:

- Both Isolation Forest and Random Forest `.onnx` binaries and metadata `.json` files
- ONNX parity test vectors (`rf_onnx_parity_vectors.json`)
- Raw and processed behavioural recordings (`LOWKEY_DATASET/`, `LOWKEY_PROCESSED/`, `imposter_data/`, `friend_test_*/`)
- Local CSV, SQLite `.db`, `.pkl`, and `.png` exports
- User PINs, account passwords, and device logs

Always run `git status` before committing to ensure no private models, datasets, or credentials are staged.

## Disclaimer

LOWKEY is intended exclusively for academic research and experimentation. Behavioural signals vary across tasks, posture, device hardware, and usage conditions. Do not rely on LOWKEY as the sole security mechanism protecting a device, account, or sensitive data.
