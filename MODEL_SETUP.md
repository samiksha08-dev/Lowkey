# LOWKEY Local Model Setup Guide

> **Important:** **None** of the four ONNX model binaries or metadata files are tracked in Git. Both the production Isolation Forest files and the experimental Random Forest files are excluded by `.gitignore` and must be provisioned locally before building or testing on-device inference.

---

## 1. Required Model Files

Place all four files in `app/src/main/assets/`:

```text
app/src/main/assets/
|-- lowkey_model_b_compact.onnx                # Production Isolation Forest model
|-- lowkey_model_b_onnx_metadata.json          # Production Isolation Forest metadata
|-- lowkey_model_b_rf_multi_participant.onnx   # Experimental Random Forest model
`-- lowkey_model_b_rf_onnx_metadata.json       # Experimental Random Forest metadata
```

*(Optional for RF instrumented parity tests only: `app/src/androidTest/assets/rf_onnx_parity_vectors.json`, also excluded by `.gitignore`.)*

---

## 2. Production Isolation Forest vs. Experimental Random Forest

| Aspect | Production Baseline: Isolation Forest | Experimental Candidate: Random Forest |
|---|---|---|
| **Model file** | `lowkey_model_b_compact.onnx` | `lowkey_model_b_rf_multi_participant.onnx` |
| **Metadata file** | `lowkey_model_b_onnx_metadata.json` | `lowkey_model_b_rf_onnx_metadata.json` |
| **Status** | Established owner-baseline model (preserved unchanged) | Active experimental multi-participant detector |
| **Android engine** | `LowkeyOnnxEngine` | `LowkeyRfOnnxEngine` (fed by `EnhancedFeatureCalculator` & `BehaviourWindowProcessor`) |
| **Learning approach** | Unsupervised one-class anomaly detector (300 trees) | Supervised binary classifier (500 trees: `GENUINE` vs `IMPOSTOR`) |
| **Features** | 7 basic window features | 22 enhanced window features (7 basic + 4 tap + 5 scroll + 6 motion dynamics) |
| **Preprocessing** | `StandardScaler` mean/scale loaded from metadata | Raw `FLOAT32` features (no external scaler) |
| **Window rule** | 10s window, $\ge 30$ accel samples, $\ge 1$ touch event | 10s window, $\ge 30$ accel samples, $\ge 1$ touch event |
| **Decision rule** | `score_samples < anomaly_threshold` $\rightarrow$ anomalous | `impostor_probability >= impostor_probability_threshold` $\rightarrow$ `SUSPICIOUS` |
| **Runtime protection** | Standalone smoke-tested inference engine | Wired through `MonitoringService` and `SecurityManager` to trigger `ProtectionOverlayService` |

Do **not** mix a model binary from one training run with metadata from another. Each engine validates the exact input/output tensor names, feature order, and threshold from its matching metadata JSON at startup.

---

## 3. Obtaining the Model Files (Collaborators)

Because personalized behavioural models and participant-derived weights are kept private:

1. **Request the four model files privately from the project owner** over a secure/private channel (never request or share model binaries in public issues or pull requests).
2. Ensure the directory `app/src/main/assets/` exists in your local clone.
3. Copy all four files into `app/src/main/assets/`:
   - `lowkey_model_b_compact.onnx`
   - `lowkey_model_b_onnx_metadata.json`
   - `lowkey_model_b_rf_multi_participant.onnx`
   - `lowkey_model_b_rf_onnx_metadata.json`
4. If you also plan to run the Random Forest parity instrumentation tests (`LowkeyRfOnnxEngineInstrumentedTest` and `LivePipelineEndToEndInstrumentedTest`), request `rf_onnx_parity_vectors.json` privately and copy it to `app/src/androidTest/assets/rf_onnx_parity_vectors.json`.

*(Note for maintainers with local authorized datasets: the conversion scripts `convert_model_b_compact.py` and `convert_model_b_rf_to_onnx.py` regenerate these artifacts locally without modifying tracked source files.)*

---

## 4. Setup and Build Steps

### Prerequisites

- **Android Studio** (with embedded JDK 11+ and Android SDK installed)
- **Physical Android device** (with accelerometer, USB debugging enabled) for on-device behavioural monitoring and `connectedDebugAndroidTest`

### Step-by-Step Build

1. **Clone the repository** and open the project in Android Studio.
2. **Verify local SDK configuration** in `local.properties` (automatically managed by Android Studio; ignored by Git).
3. **Add the four private model files** to `app/src/main/assets/` as described in Section 3.
4. **Verify Git hygiene** before building or committing:
   ```bash
   git status
   ```
   Confirm that no `.onnx`, model metadata `.json`, `.csv`, `.db`, or dataset directories appear as untracked/staged changes.
5. **Sync Gradle** in Android Studio, or build from the command line:

   - **Windows PowerShell:**
     ```powershell
     .\gradlew.bat assembleDebug
     ```
   - **macOS / Linux / Git Bash:**
     ```bash
     ./gradlew assembleDebug
     ```

   The debug APK is generated at `app/build/outputs/apk/debug/app-debug.apk`.

---

## 5. Testing & Device Configuration

### Run Local Unit Tests

```powershell
.\gradlew.bat testDebugUnitTest
```

### Run On-Device Instrumented Tests

Connect a physical Android device with USB debugging authorized:

```powershell
.\gradlew.bat connectedDebugAndroidTest
```

- `LowkeyOnnxEngineInstrumentedTest` verifies the **Production Isolation Forest** asset loads and scores cleanly.
- `LowkeyRfOnnxEngineInstrumentedTest` and `LivePipelineEndToEndInstrumentedTest` verify the **Experimental Random Forest** ONNX asset and live 22-feature pipeline (requires `rf_onnx_parity_vectors.json` in `app/src/androidTest/assets/`).
- `OwnerAuthAndRecoveryInstrumentedTest` verifies owner PIN setup/verification, `BiometricActivity` manifest registration, device-credential recovery gating, missing-PIN blocking, and service cleanup.

### First-Time Device Setup Before Enabling Monitoring

1. Create or log into a local account in the app.
2. Open **Profile → PIN** and configure a **4-digit Owner PIN** (monitoring cannot start without an Owner PIN configured).
3. *(Optional)* Open **Profile → Biometric** to enable fingerprint unlock if a fingerprint is enrolled on the device.
4. Return to the **Dashboard** and toggle **Behavioural monitoring** ON; when prompted, grant:
   - **Accessibility Service** (`Tap Behaviour Monitoring`)
   - **Display over other apps** (`SYSTEM_ALERT_WINDOW`)

---

## 6. Repository Privacy Rules

Never commit, stage, or force-add (`git add -f`) any of the following to the public repository:

- Any `.onnx` model binary or model metadata `.json`
- Parity vector fixtures (`rf_onnx_parity_vectors.json`)
- Raw or processed datasets (`LOWKEY_DATASET/`, `LOWKEY_PROCESSED/`, `imposter_data/`, `friend_test_*/`, `*.csv`, `*.db`, `*.pkl`)
- User credentials, PINs, passwords, or device logcat exports containing personal activity
