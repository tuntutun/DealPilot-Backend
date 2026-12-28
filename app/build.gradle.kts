plugins { id("com.android.application"); kotlin("android") }
// The backend commit actually built, reported by the phone's deployment info.
val backendCommit: String = runCatching {
    providers.exec { commandLine("git", "-C", rootDir.absolutePath, "rev-parse", "HEAD") }
        .standardOutput.asText.get().trim()
}.getOrDefault("").takeIf { it.matches(Regex("[0-9a-f]{40}")) } ?: "unknown"
android {
    namespace = "com.dealpilot.mobile"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.dealpilot.mobile"
        minSdk = 30
        targetSdk = 35
        versionCode = 148
        versionName = "0.6.36-server"
        buildConfigField("String", "BACKEND_COMMIT", "\"$backendCommit\"")
        // The kernel runs on the DealPilot server; the phone reaches it over HTTPS with
        // this certificate public-key pin (self-signed until the server has a filed domain).
        buildConfigField("String", "DEALPILOT_SERVER_URL", "\"https://115.190.223.196:8443\"")
        buildConfigField("String", "DEALPILOT_SERVER_PIN", "\"sha256/tPGAPR3k1y0fCu2crNcZnaNyK5v1V3n7ycdnESXCFU8=\"")
        ndk { abiFilters += listOf("arm64-v8a") }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    sourceSets.getByName("main").java.srcDir(rootProject.file("dependencies/frontend/android/src/main/java"))
    sourceSets.getByName("test").resources.srcDir(rootProject.file("tests/fixtures"))
    sourceSets.getByName("test").resources.srcDir(rootProject.file("dependencies/frontend/tests/shared"))
    buildFeatures { buildConfig = true }
    // CI signs every test APK with one fixed key so a newer build installs over the
    // previous one and keeps the phone's saved model keys. Local builds without the
    // variables keep using the machine's own debug key.
    val signingStore = providers.environmentVariable("DEALPILOT_SIGNING_STORE_FILE").orNull
    if (signingStore != null) {
        val signingPassword = providers.environmentVariable("DEALPILOT_SIGNING_PASSWORD").get()
        signingConfigs.create("dealpilotTest") {
            storeFile = file(signingStore)
            storeType = "pkcs12"
            storePassword = signingPassword
            keyAlias = providers.environmentVariable("DEALPILOT_SIGNING_ALIAS").orElse("dealpilot-test").get()
            keyPassword = signingPassword
        }
        buildTypes.getByName("debug").signingConfig = signingConfigs.getByName("dealpilotTest")
    }
}
dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.google.mlkit:text-recognition-chinese:16.0.1")
    // PP-OCRv6 tiny shadow OCR (PaddleOcrShadow); results are logged only.
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.20.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("org.json:json:20240303")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}
