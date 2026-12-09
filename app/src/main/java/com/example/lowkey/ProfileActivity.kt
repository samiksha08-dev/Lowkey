package com.example.lowkey

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.edit
import com.example.lowkey.security.OwnerAuthManager

class ProfileActivity : AppCompatActivity() {

    private lateinit var profileName: TextView
    private lateinit var profileEmail: TextView
    private lateinit var detailName: TextView
    private lateinit var detailEmail: TextView
    private lateinit var pinStatusView: TextView
    private lateinit var biometricStatusView: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_profile)

        profileName = findViewById(R.id.tvProfileName)
        profileEmail = findViewById(R.id.tvProfileEmail)
        detailName = findViewById(R.id.tvDetailName)
        detailEmail = findViewById(R.id.tvDetailEmail)
        pinStatusView = findViewById(R.id.tvPinStatus)
        biometricStatusView = findViewById(R.id.tvBiometricRowStatus)

        val homeTab = findViewById<TextView>(R.id.profileNavHome)
        val pinRow = findViewById<LinearLayout>(R.id.rowPin)
        val biometricRow = findViewById<LinearLayout>(R.id.rowBiometric)
        val editProfile = findViewById<Button>(R.id.btnEditProfile)
        val changePassword = findViewById<Button>(R.id.btnChangePassword)
        val logout = findViewById<Button>(R.id.btnLogout)

        refreshProfileAndSecurityStatus()

        // HOME
        homeTab.setOnClickListener {
            startActivity(Intent(this, DashboardActivity::class.java))
            finish()
        }

        // EDIT PROFILE
        editProfile.setOnClickListener {
            startActivity(Intent(this, EditProfileActivity::class.java))
        }

        // PIN
        pinRow.setOnClickListener {
            startActivity(Intent(this, PinActivity::class.java))
        }

        // BIOMETRIC
        biometricRow.setOnClickListener {
            startActivity(Intent(this, BiometricActivity::class.java))
        }

        // CHANGE PASSWORD
        changePassword.setOnClickListener {
            startActivity(Intent(this, ChangePasswordActivity::class.java))
        }

        // LOG OUT
        logout.setOnClickListener {
            getSharedPreferences(OwnerAuthManager.PREFS_NAME, MODE_PRIVATE).edit {
                putBoolean("isLoggedIn", false)
            }

            val intent = Intent(this, MainActivity::class.java)
            intent.flags =
                Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK
            startActivity(intent)
            finish()
        }
    }

    override fun onResume() {
        super.onResume()
        refreshProfileAndSecurityStatus()
    }

    private fun refreshProfileAndSecurityStatus() {
        val preferences = getSharedPreferences(OwnerAuthManager.PREFS_NAME, MODE_PRIVATE)
        val name = preferences.getString("name", "User")
        val email = preferences.getString("email", "Not available")

        profileName.text = name
        profileEmail.text = email
        detailName.text = name
        detailEmail.text = email

        if (OwnerAuthManager.hasOwnerPin(this)) {
            pinStatusView.text = "Configured  ›"
            pinStatusView.setTextColor(Color.parseColor("#67E8D5"))
        } else {
            pinStatusView.text = "Not set  ›"
            pinStatusView.setTextColor(Color.parseColor("#FFB4AB"))
        }

        when {
            OwnerAuthManager.isFingerprintUnlockReady(this) -> {
                biometricStatusView.text = "Enabled  ›"
                biometricStatusView.setTextColor(Color.parseColor("#67E8D5"))
            }
            OwnerAuthManager.isBiometricEnabled(this) -> {
                biometricStatusView.text = "Unavailable  ›"
                biometricStatusView.setTextColor(Color.parseColor("#FFB4AB"))
            }
            else -> {
                biometricStatusView.text = "Not set  ›"
                biometricStatusView.setTextColor(Color.parseColor("#9AAEC4"))
            }
        }
    }
}
