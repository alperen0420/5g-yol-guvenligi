package expo.modules.trafikyzfinal

import android.app.Activity
import android.app.Application
import android.os.Bundle
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

object AppVisibilityTracker : Application.ActivityLifecycleCallbacks {
  private val installed = AtomicBoolean(false)
  private val startedActivities = AtomicInteger(0)

  fun install(application: Application) {
    if (installed.compareAndSet(false, true)) {
      application.registerActivityLifecycleCallbacks(this)
    }
  }

  fun assumeVisible() {
    if (startedActivities.get() == 0) startedActivities.set(1)
  }

  fun isVisible(): Boolean = startedActivities.get() > 0

  override fun onActivityStarted(activity: Activity) {
    startedActivities.incrementAndGet()
  }

  override fun onActivityStopped(activity: Activity) {
    startedActivities.updateAndGet { value -> (value - 1).coerceAtLeast(0) }
  }

  override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) = Unit
  override fun onActivityResumed(activity: Activity) = Unit
  override fun onActivityPaused(activity: Activity) = Unit
  override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit
  override fun onActivityDestroyed(activity: Activity) = Unit
}
