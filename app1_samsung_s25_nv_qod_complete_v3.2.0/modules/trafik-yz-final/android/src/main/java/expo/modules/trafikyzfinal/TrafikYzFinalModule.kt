package expo.modules.trafikyzfinal

import android.webkit.CookieManager
import expo.modules.kotlin.Promise
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.util.concurrent.Executors

class TrafikYzFinalModule : Module() {
  private val ioExecutor = Executors.newCachedThreadPool()
  private val androidContext
    get() = appContext.reactContext
      ?: throw FinalNativeException("ANDROID_CONTEXT_UNAVAILABLE", "Android uygulama bağlamı kullanılamıyor.")
  private val assetServer by lazy { AssetServer(androidContext) }
  private val files by lazy { FileOperations(androidContext) }
  private val recordings by lazy { HlsRecordingManager(androidContext, ioExecutor) }
  private val cellular by lazy { CellularNetworkManager(androidContext) }
  private val network by lazy {
    val context = androidContext
    NetworkOperations(files, cellular) { requestId, progress, phase ->
      RecordingForegroundService.update(
        context,
        requestId,
        progress,
        "Video backend'e aktarılıyor"
      )
      sendEvent(
        "onProgress",
        mapOf(
          "requestId" to requestId,
          "progress" to progress,
          "payload" to mapOf("phase" to phase)
        )
      )
    }
  }

  override fun definition() = ModuleDefinition {
    Name("TrafikYzFinal")
    Events("onProgress")

    AsyncFunction("ensureAssetServer") { promise: Promise ->
      ioExecutor.execute {
        resolve(promise) { assetServer.ensureStarted() }
      }
    }

    AsyncFunction("startHlsRecording") { options: HlsRecordingOptions ->
      recordings.start(options)
    }

    AsyncFunction("resolveHlsVariant") { options: HlsVariantOptions, promise: Promise ->
      ioExecutor.execute {
        resolve(promise) { recordings.resolve(options) }
      }
    }

    AsyncFunction("getRecordingStatus") { jobId: String ->
      recordings.status(jobId)
    }

    AsyncFunction("cleanupRun") { jobId: String, promise: Promise ->
      ioExecutor.execute {
        resolve(promise) { recordings.cleanup(jobId) }
      }
    }

    AsyncFunction("prepareLifeboxArchive") { options: ArchiveOptions, promise: Promise ->
      ioExecutor.execute {
        resolve(promise) { files.prepareArchive(options) }
      }
    }

    AsyncFunction("shareArchive") { options: ShareOptions, promise: Promise ->
      val activity = appContext.currentActivity
      if (activity == null) {
        promise.reject("ACTIVITY_UNAVAILABLE", "Paylaşım ekranı şu anda açılamıyor.", null)
      } else {
        activity.runOnUiThread {
          resolve(promise) { files.shareArchive(activity, options) }
        }
      }
    }

    AsyncFunction("uploadVideo") { options: UploadOptions, promise: Promise ->
      executeForeground(
        promise,
        options.requestId.ifBlank { options.flowId },
        "Video backend'e aktarılıyor"
      ) { network.upload(options) }
    }

    AsyncFunction("httpRequest") { options: HttpRequestOptions, promise: Promise ->
      ioExecutor.execute {
        resolve(promise) { network.request(options) }
      }
    }

    AsyncFunction("acquireCellularNetwork") { options: CellularNetworkOptions, promise: Promise ->
      ioExecutor.execute {
        resolve(promise) {
          cellular.acquireAndBind(options.timeoutMs.toLong().coerceIn(5_000L, 30_000L))
        }
      }
    }

    AsyncFunction("clearAuthCookies") { promise: Promise ->
      val activity = appContext.currentActivity
      if (activity == null) {
        promise.reject("ACTIVITY_UNAVAILABLE", "Doğrulama oturumu temizlenemedi.", null)
      } else {
        activity.runOnUiThread {
          try {
            val cookieManager = CookieManager.getInstance()
            cookieManager.removeAllCookies { removed ->
              cookieManager.flush()
              promise.resolve(mapOf("cleared" to removed))
            }
          } catch (error: Exception) {
            promise.reject("AUTH_COOKIE_CLEAR_FAILED", "Eski doğrulama oturumu temizlenemedi.", error)
          }
        }
      }
    }

    AsyncFunction("getNetworkStatus") { promise: Promise ->
      ioExecutor.execute {
        resolve(promise) { cellular.status() }
      }
    }

    AsyncFunction("releaseCellularNetwork") { promise: Promise ->
      ioExecutor.execute {
        resolve(promise) { cellular.release() }
      }
    }

    OnDestroy {
      cellular.release()
      recordings.shutdown()
      ioExecutor.shutdownNow()
    }
  }

  private fun resolve(promise: Promise, operation: () -> Any?) {
    try {
      promise.resolve(operation())
    } catch (error: FinalNativeException) {
      promise.reject(error.nativeCode, error.message, error)
    } catch (error: Exception) {
      promise.reject("NATIVE_OPERATION_FAILED", "Native işlem güvenli biçimde tamamlanamadı.", error)
    }
  }

  private fun executeForeground(
    promise: Promise,
    operationId: String,
    label: String,
    operation: () -> Any?
  ) {
    val context = try {
      androidContext
    } catch (error: Exception) {
      promise.reject("ANDROID_CONTEXT_UNAVAILABLE", "Android uygulama bağlamı kullanılamıyor.", error)
      return
    }
    try {
      RecordingForegroundService.start(context, operationId, label)
    } catch (error: Exception) {
      promise.reject("FOREGROUND_SERVICE_FAILED", "Android foreground işlemi başlatılamadı.", error)
      return
    }
    ioExecutor.execute {
      try {
        resolve(promise, operation)
      } finally {
        RecordingForegroundService.stop(context, operationId)
      }
    }
  }
}
