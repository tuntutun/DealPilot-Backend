package com.dealpilot.mobile

import android.app.Application

class MobileApplication : Application() {
    lateinit var controller: MobileController
        private set
    override fun onCreate() {
        super.onCreate()
        controller = MobileController(this)
    }
}
