package expo.modules.trafikyzfinal

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat

class RecordingForegroundService : Service() {
  override fun onCreate() {
    super.onCreate()
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      val channel = NotificationChannel(
        CHANNEL_ID,
        "Trafik YZ veri işlemleri",
        NotificationManager.IMPORTANCE_LOW
      ).apply {
        description = "Final HLS kaydı ve video aktarımı sürerken işlemi etkin tutar."
        setShowBadge(false)
      }
      getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }
  }

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    val jobId = intent?.getStringExtra(EXTRA_JOB_ID).orEmpty()
    val label = intent?.getStringExtra(EXTRA_LABEL).orEmpty().ifBlank { "Video hazırlanıyor" }
    val progress = intent?.getIntExtra(EXTRA_PROGRESS, 0)?.coerceIn(0, 100) ?: 0
    ServiceCompat.startForeground(
      this,
      NOTIFICATION_ID,
      notification(jobId, label, progress),
      ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
    )
    return START_NOT_STICKY
  }

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onDestroy() {
    ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
    super.onDestroy()
  }

  private fun notification(jobId: String, label: String, progress: Int) = NotificationCompat.Builder(this, CHANNEL_ID)
    .setSmallIcon(applicationInfo.icon.takeIf { it != 0 } ?: android.R.drawable.stat_sys_download)
    .setContentTitle("Trafik YZ işlemi sürüyor")
    .setContentText(if (progress > 0) "$label · %$progress" else label)
    .setContentIntent(launchIntent())
    .setOnlyAlertOnce(true)
    .setOngoing(true)
    .setProgress(100, progress, progress <= 0)
    .setSubText(jobId.takeLast(10))
    .build()

  private fun launchIntent(): PendingIntent? {
    val intent = packageManager.getLaunchIntentForPackage(packageName) ?: return null
    intent.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
    return PendingIntent.getActivity(
      this,
      0,
      intent,
      PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
    )
  }

  companion object {
    private const val CHANNEL_ID = "trafik_yz_recording"
    private const val EXTRA_JOB_ID = "jobId"
    private const val EXTRA_LABEL = "label"
    private const val EXTRA_PROGRESS = "progress"
    private const val NOTIFICATION_ID = 7401

    fun start(context: Context, jobId: String, label: String = "HLS yayını hazırlanıyor") {
      val intent = Intent(context, RecordingForegroundService::class.java)
        .putExtra(EXTRA_JOB_ID, jobId)
        .putExtra(EXTRA_LABEL, label)
      ContextCompat.startForegroundService(context, intent)
    }

    fun update(context: Context, jobId: String, progress: Int, label: String = "Video hazırlanıyor") {
      val launchIntent = context.packageManager.getLaunchIntentForPackage(context.packageName)
      val contentIntent = launchIntent?.let {
        it.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
        PendingIntent.getActivity(
          context,
          0,
          it,
          PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
      }
      val notification = NotificationCompat.Builder(context, CHANNEL_ID)
        .setSmallIcon(context.applicationInfo.icon.takeIf { it != 0 } ?: android.R.drawable.stat_sys_download)
        .setContentTitle("Trafik YZ işlemi sürüyor")
        .setContentText("$label · %${progress.coerceIn(0, 100)}")
        .setContentIntent(contentIntent)
        .setOnlyAlertOnce(true)
        .setOngoing(true)
        .setProgress(100, progress.coerceIn(0, 100), false)
        .setSubText(jobId.takeLast(10))
        .build()
      try {
        NotificationManagerCompat.from(context).notify(NOTIFICATION_ID, notification)
      } catch (_: SecurityException) {
        // Android 13+ bildirim izni reddedilse de foreground iş platform tarafından sürdürülür.
      }
    }

    fun stop(context: Context, jobId: String) {
      if (jobId.isBlank()) return
      context.stopService(Intent(context, RecordingForegroundService::class.java))
      try {
        NotificationManagerCompat.from(context).cancel(NOTIFICATION_ID)
      } catch (_: SecurityException) {
        // Bildirim izni kapalı olabilir.
      }
    }
  }
}
