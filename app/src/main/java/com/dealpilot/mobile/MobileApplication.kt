package com.dealpilot.mobile

import android.app.Application
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class MobileApplication : Application() {
    lateinit var controller: MobileController
        private set
    override fun onCreate() {
        super.onCreate()
        controller = MobileController(this)
    }
}
