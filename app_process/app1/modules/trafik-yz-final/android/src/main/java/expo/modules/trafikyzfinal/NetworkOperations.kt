package expo.modules.trafikyzfinal

import android.webkit.CookieManager
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.BufferedSink
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.math.roundToInt

private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

class NetworkOperations(
  private val files: FileOperations,
  private val cellular: CellularNetworkManager,
  private val emitProgress: (requestId: String, progress: Int, phase: String) -> Unit
) {
  private val apiClient = OkHttpClient.Builder()
    .connectTimeout(20, TimeUnit.SECONDS)
    .readTimeout(60, TimeUnit.SECONDS)
    .writeTimeout(60, TimeUnit.SECONDS)
    .callTimeout(90, TimeUnit.SECONDS)
    .retryOnConnectionFailure(true)
    .build()
  private val uploadClient = apiClient.newBuilder()
    .connectTimeout(30, TimeUnit.SECONDS)
    .readTimeout(10, TimeUnit.MINUTES)
    .writeTimeout(10, TimeUnit.MINUTES)
    .callTimeout(10, TimeUnit.MINUTES)
    .build()

  fun request(options: HttpRequestOptions): Map<String, Any?> {
    val endpoint = requireHttpUrl(options.endpointUrl)
    val method = options.method.uppercase()
    if (method !in setOf("GET", "POST", "PUT", "PATCH", "DELETE")) {
      throw FinalNativeException("HTTP_METHOD_UNSUPPORTED", "Desteklenmeyen HTTP yöntemi.")
    }

    val builder = Request.Builder().url(endpoint).header("Accept", "application/json")
    options.headers.forEach { (name, value) ->
      if (isAllowedHeader(name)) builder.header(name, value)
    }
    attachCookies(builder, endpoint)

    val body = options.bodyJson?.toRequestBody(JSON_MEDIA_TYPE)
    if (method in setOf("POST", "PUT", "PATCH")) {
      builder.method(method, body ?: "{}".toRequestBody(JSON_MEDIA_TYPE))
    } else {
      builder.method(method, null)
    }

    cellular.clientFor(apiClient, options.networkPolicy).newCall(builder.build()).execute().use { response ->
      persistCookies(endpoint, response.headers.values("Set-Cookie"))
      val responseText = response.body?.string().orEmpty()
      val parsed = parseJsonObject(responseText)
      if (!response.isSuccessful) {
        val safeMessage = parsed?.get("message")?.toString()?.take(240)
          ?: "Canlı sistem HTTP ${response.code} yanıtı verdi."
        throw FinalNativeException("HTTP_${response.code}", safeMessage)
      }
      return parsed ?: emptyMap()
    }
  }

  fun upload(options: UploadOptions): Map<String, Any?> {
    val endpoint = requireHttpUrl(options.endpointUrl)
    val source = files.requirePrivateFile(options.fileUri)
    if (!source.isFile || source.length() <= 0) {
      throw FinalNativeException("UPLOAD_FILE_MISSING", "Yüklenecek video.mp4 dosyası bulunamadı.")
    }
    if (options.fileSizeBytes > 0 && source.length() != options.fileSizeBytes.toLong()) {
      throw FinalNativeException("UPLOAD_SIZE_MISMATCH", "MP4 dosya boyutu doğrulanamadı.")
    }
    if (!Regex("^[a-fA-F0-9]{64}$").matches(options.sha256)) {
      throw FinalNativeException("UPLOAD_SHA256_INVALID", "MP4 SHA-256 değeri geçersiz.")
    }
    if (options.idempotencyKey.isBlank()) {
      throw FinalNativeException("IDEMPOTENCY_KEY_MISSING", "Yükleme idempotency anahtarı eksik.")
    }

    var lastError: Exception? = null
    repeat(3) { attempt ->
      try {
        val response = executeUpload(
          cellular.clientFor(uploadClient, options.networkPolicy),
          endpoint,
          source,
          options
        )
        if (response.first in 500..599 && attempt < 2) {
          Thread.sleep(750L * (attempt + 1))
          return@repeat
        }
        if (response.first != 202) {
          val parsed = parseJsonObject(response.second)
          val message = parsed?.get("message")?.toString()?.take(240)
            ?: "Backend yüklemeyi kabul etmedi (HTTP ${response.first})."
          throw FinalNativeException("UPLOAD_HTTP_${response.first}", message)
        }

        val payload = parseJsonObject(response.second)
          ?: throw FinalNativeException("UPLOAD_RESPONSE_INVALID", "Backend geçerli bir 202 JSON yanıtı döndürmedi.")
        if (payload["uploadId"]?.toString().isNullOrBlank() || payload["jobId"]?.toString().isNullOrBlank()) {
          throw FinalNativeException("UPLOAD_IDS_MISSING", "202 yanıtında uploadId veya jobId bulunamadı.")
        }
        if (payload["accepted"] != true || payload["status"]?.toString()?.uppercase() != "PROCESSING") {
          throw FinalNativeException(
            "UPLOAD_ACCEPTANCE_INVALID",
            "202 yanıtı accepted=true ve status=PROCESSING kanıtını içermiyor."
          )
        }
        emitProgress(options.requestId, 100, "UPLOADED")
        return payload
      } catch (error: FinalNativeException) {
        throw error
      } catch (error: IOException) {
        lastError = error
        if (attempt < 2) Thread.sleep(750L * (attempt + 1))
      }
    }

    throw FinalNativeException(
      "UPLOAD_NETWORK_FAILED",
      "Video aktarımı ağ bağlantısı nedeniyle tamamlanamadı; aynı dosya güvenle yeniden denenebilir.",
      lastError
    )
  }

  private fun executeUpload(
    client: OkHttpClient,
    endpoint: String,
    source: File,
    options: UploadOptions
  ): Pair<Int, String> {
    val videoBody = ProgressRequestBody(source, options.mimeType) { progress ->
      emitProgress(options.requestId, progress, "UPLOADING")
    }
    val multipart = MultipartBody.Builder()
      .setType(MultipartBody.FORM)
      .addFormDataPart("video", safeFileName(options.fileName, "video.mp4"), videoBody)
      .addFormDataPart("sha256", options.sha256)
      .addFormDataPart("durationSeconds", options.durationSeconds.toString())
      .addFormDataPart("flowId", options.flowId)
      .addFormDataPart("correlationId", options.correlationId)
      .build()

    val builder = Request.Builder()
      .url(endpoint)
      .post(multipart)
      .header("Accept", "application/json")
      .header("X-Flow-ID", options.flowId)
      .header("X-Correlation-ID", options.correlationId)
      .header("X-Request-ID", options.requestId)
      .header("Idempotency-Key", options.idempotencyKey)
    options.authorization.takeIf { it.startsWith("Bearer ") }?.let {
      builder.header("Authorization", it)
    }
    attachCookies(builder, endpoint)

    client.newCall(builder.build()).execute().use { response ->
      persistCookies(endpoint, response.headers.values("Set-Cookie"))
      return response.code to response.body?.string().orEmpty()
    }
  }

  private fun attachCookies(builder: Request.Builder, endpoint: String) {
    CookieManager.getInstance().getCookie(endpoint)?.takeIf(String::isNotBlank)?.let {
      builder.header("Cookie", it)
    }
  }

  private fun persistCookies(endpoint: String, cookies: List<String>) {
    if (cookies.isEmpty()) return
    val manager = CookieManager.getInstance()
    cookies.forEach { manager.setCookie(endpoint, it) }
    manager.flush()
  }

  private fun isAllowedHeader(name: String): Boolean = name.lowercase() in setOf(
    "x-flow-id",
    "x-correlation-id",
    "x-request-id",
    "idempotency-key",
    "authorization"
  )
}

private class ProgressRequestBody(
  private val file: File,
  mediaType: String,
  private val onProgress: (Int) -> Unit
) : RequestBody() {
  private val contentType = mediaType.ifBlank { "video/mp4" }.toMediaType()

  override fun contentType() = contentType

  override fun contentLength(): Long = file.length()

  override fun writeTo(sink: BufferedSink) {
    val total = contentLength().coerceAtLeast(1L)
    var written = 0L
    var lastProgress = -1
    file.inputStream().buffered().use { input ->
      val buffer = ByteArray(64 * 1024)
      while (true) {
        val count = input.read(buffer)
        if (count < 0) break
        sink.write(buffer, 0, count)
        written += count
        val progress = ((written.toDouble() / total.toDouble()) * 100.0).roundToInt().coerceIn(0, 100)
        if (progress != lastProgress) {
          lastProgress = progress
          onProgress(progress)
        }
      }
    }
  }
}

private fun parseJsonObject(value: String): Map<String, Any?>? {
  if (value.isBlank()) return emptyMap()
  return try {
    jsonObjectToMap(JSONObject(value))
  } catch (_: Exception) {
    null
  }
}

private fun jsonObjectToMap(value: JSONObject): Map<String, Any?> = buildMap {
  value.keys().forEach { key -> put(key, jsonValue(value.opt(key))) }
}

private fun jsonArrayToList(value: JSONArray): List<Any?> =
  (0 until value.length()).map { index -> jsonValue(value.opt(index)) }

private fun jsonValue(value: Any?): Any? = when (value) {
  JSONObject.NULL, null -> null
  is JSONObject -> jsonObjectToMap(value)
  is JSONArray -> jsonArrayToList(value)
  else -> value
}
