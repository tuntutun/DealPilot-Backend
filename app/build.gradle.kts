plugins { id("com.android.application"); kotlin("android"); id("com.chaquo.python") }
android {
    namespace = "com.dealpilot.mobile"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.dealpilot.mobile"
        minSdk = 30
        targetSdk = 35
        versionCode = 21
        versionName = "0.5.20-pc-qwen"
        ndk { abiFilters += listOf("arm64-v8a") }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    sourceSets.getByName("main").assets.srcDir(rootProject.file("kernel"))
    sourceSets.getByName("main").java.srcDir(rootProject.file("dependencies/frontend/android/src/main/java"))
    buildFeatures { buildConfig = true }
}
chaquopy {
    defaultConfig {
        version = "3.11"
        val python = providers.environmentVariable("DEALPILOT_BUILD_PYTHON").orNull
        if (python != null) buildPython(python)
        pip { install("Pillow==11.0.0") }
    }
}
dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.google.mlkit:text-recognition-chinese:16.0.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}
