# Final v4 kabul kapıları

Bu sürüm Android final uygulaması, FastAPI repo yaması ve repo-kökü CI workflow'u birlikte düşünülerek hazırlanmıştır.

| # | Uygulanan kabul kapısı | Otomatik doğrulama |
|---|---|---|
| 1 | Backend hem mevcut `/api/v1` yollarını hem `feature/app` uyumluluk yollarını sunar. | Backend endpoint testleri |
| 2 | Form POST → 302 → Open Gateway; callback `trafikyz://auth/callback`; `prompt=none` isteğe bağlıdır. | Backend OAuth testleri + mobil kaynak testi |
| 3 | Final build açıkça `EXPO_PUBLIC_TRAFIK_YZ_MODE=live` ister; çıktı `trafik-yz-final-release.apk` olur. | Build-script testi |
| 4 | QoD cevabı 201 kanıtı, 300 sn, profil ve session ID ile normalize edilir. | Backend + mobil QoD testleri |
| 5 | Upload alanları, gerçek SHA-256 ve idempotency anahtarı doğrulanır; `runId`, `jobId` olarak eşlenir. | Backend çift-upload testi |
| 6 | `UploadStatus.READY` aynı MP4'ün idempotent yeniden gönderimine izin verir. | Durum makinesi testi |
| 7 | Docker referansı digest ile sabitlenir; backend Docker inspect yapar; mobil digest eşleşmeden upload başlatmaz. | Backend build-info + mobil preflight testi |
| 8 | Wi-Fi NV öncesi engellenir; hücresel ağ `INTERNET` ve `VALIDATED` olmadan kabul edilmez. | Native kaynak testi; gerçek SIM cihaz kapısı |
| 9 | Android 13+ bildirim izni kayıt öncesinde uygulama içinden istenir. | Native köprü testi; cihaz izin ekranı kapısı |
| 10 | 1920×1080/426×240 seçim, 113,92 sn kırpma, çözünürlük, ses izi, A/V Δ ≤ 0,5 sn, toplam ≤ 300 sn ve arka plan gözlemi kayda alınır. | Native kaynak testi + `npm run android:s25:qualify` fiziksel kapısı |
| 11 | Global cleartext kapalıdır; yalnız paket içi `127.0.0.1` ve build'de verilen HTTP VM hostu açılır. | Config-plugin ve üretilen XML testi |
| 12 | Workflow repo kökündedir; `feature/app` push ve manuel tetikleme desteklenir. | Workflow kaynak testi |
| 13 | `web/assets/road-demo.mp4` pakettedir. | HTTP/statik asset testi |
| 14 | `npm run ios`, Expo iOS yapılandırması ve iOS destek iddiası kaldırılmıştır. | Android-only paket testi |

## Fiziksel Galaxy S25 kapısı

Kod ve emülatör doğrulaması fiziksel SIM/HLS provasının yerine geçmez. Final APK ve gerçek yapılandırma hazır olduğunda:

```bash
npm run android:s25:qualify -- dist/trafik-yz-final-release.apk
```

Komut bağlı cihazın `SM-S931*`, Android API 35+, SIM hazır, mobil veri açık ve yeterli depolama koşullarını kontrol eder; APK'yı kurar ve üç gerçek kayıt bekler. Kayıtlardan en az biri uygulama arka plandayken tamamlanmalıdır. Üç kaydın süre, çözünürlük, ses izi, A/V süre farkı ve 300 saniyelik tamamlama sınırı native loglardan doğrulanır.
