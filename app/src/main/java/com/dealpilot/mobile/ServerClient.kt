package com.dealpilot.mobile

import android.util.Base64
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

class ServerAuthException(message: String) : IOException(message)

/**
 * HTTPS to the DealPilot server. Until the server has a filed domain it uses a
 * self-signed certificate, so trust is the built-in public-key pin and nothing
 * else: no system CA can stand in for it.
 */
class ServerClient(private val config: () -> ServerConfig) {
    companion object {
        private val JSON = "application/json; charset=utf-8".toMediaType()

        fun pinOf(certificate: X509Certificate): String = "sha256/" + Base64.encodeToString(
            MessageDigest.getInstance("SHA-256").digest(certificate.publicKey.encoded), Base64.NO_WRAP)

        fun trusts(certificate: X509Certificate?): Boolean =
            certificate != null && pinOf(certificate) == ServerConfig.PIN &&
                runCatching { certificate.checkValidity() }.isSuccess

        val trustManager = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
                throw CertificateException("client certificates are not used")
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
                if (chain.isEmpty() || !trusts(chain[0])) throw CertificateException("服务端证书与内置指纹不一致")
            }
            override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
        }
    }

    val http: OkHttpClient = OkHttpClient.Builder()
        .sslSocketFactory(SSLContext.getInstance("TLS").apply { init(null, arrayOf(trustManager), null) }.socketFactory, trustManager)
        // The pin already binds the server; the host must still be the configured one.
        .hostnameVerifier(HostnameVerifier { host, _ -> host == config().host() })
        .connectTimeout(15, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false).followRedirects(false).build()

    fun post(path: String, body: JSONObject, timeoutMs: Long = 60_000): JSONObject {
        val current = config()
        current.validate()
        val request = Request.Builder().url(current.base() + path)
            .header("Authorization", "Bearer ${current.token.trim()}")
            .post(body.toString().toRequestBody(JSON)).build()
        val call = http.newBuilder().readTimeout(timeoutMs, TimeUnit.MILLISECONDS)
            .callTimeout(timeoutMs + 5_000, TimeUnit.MILLISECONDS).build().newCall(request)
        call.execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (response.code == 401) throw ServerAuthException("设备 token 无效或已停用，请在设置中重新填写")
            if (!response.isSuccessful) {
                val detail = runCatching { JSONObject(text).optString("message") }.getOrDefault("").take(160)
                throw IOException("服务端 HTTP ${response.code}${if (detail.isBlank()) "" else "：$detail"}")
            }
            return JSONObject(text)
        }
    }

    /** One of the kernel calls the app used to make in-process (status, control_task, ...). */
    fun call(fn: String, vararg args: Any?, timeoutMs: Long = 60_000): JSONObject =
        post("/v1/device/call", JSONObject().put("fn", fn).put("args", JSONArray(args.map { it ?: JSONObject.NULL })), timeoutMs)
}
