
package com.example.lowkey

import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import androidx.appcompat.app.AppCompatActivity
import com.google.firebase.auth.FirebaseAuth

class SplashActivity : AppCompatActivity() {

    private val handler = Handler(Looper.getMainLooper())

    private val splashRunnable = Runnable {
        val currentUser = FirebaseAuth.getInstance().currentUser

        val nextScreen = if (currentUser != null) {
            DashboardActivity::class.java
        } else {
            MainActivity::class.java
        }

        startActivity(Intent(this, nextScreen))
        finish()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_splash)

        handler.postDelayed(splashRunnable, 1500)
    }

    override fun onDestroy() {
        handler.removeCallbacks(splashRunnable)
        super.onDestroy()
    }
}
