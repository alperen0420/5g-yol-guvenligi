# Android Final APK · Teknik Devir

## Uygulanan durum

Android final katmanı `modules/trafik-yz-final/` altında yerel Expo modülü olarak uygulanmıştır. Release APK kendi `web/` kaynaklarını içinden açar; normal çalışmada bilgisayar, QR kodu veya ayrı frontend sunucusu gerekmez.

```text
TrafikYzFinalModule
├── AssetServer                 APK içindeki ürün arayüzü
├── HlsRecordingManager        master HLS → tam 240p/1080p → MP4
├── RecordingForegroundService arka planda kayıt/upload + bildirim
├── FileOperations             çift SHA kontrolü, STORED ZIP, Lifebox paylaşımı
└── NetworkOperations          session HTTP, ilerlemeli multipart upload
```

Arayüz, native katmana `trafik-yz-native-v1` protokolüyle bağlanır. Uygulanan komutlar:

| Komut | Uygulama |
|---|---|
| `RECORD_HLS` | İşi hemen oluşturur; kaliteye göre HLS varyantını seçip Media3 Transformer'ı başlatır |
| `GET_RECORDING_STATUS` | `CAPTURING / TRANSCODING / READY / FAILED`, ilerleme ve terminal dosya bilgisini döndürür |
| `CLEANUP_RUN` | Aktif Transformer işini iptal edip yalnız ilgili app-private MP4/ZIP klasörünü siler |
| `PREPARE_LIFEBOX_ARCHIVE` | MP4'ü yeniden kodlamadan `ZipEntry.STORED` ile ZIP'e alır |
| `SHARE_ARCHIVE` | Lifebox'ı hedefler veya güvenli Android paylaşım menüsünü açar |
| `UPLOAD_VIDEO` | Dosyayı 64 KiB parçalarla multipart gönderir ve ilerleme olayı üretir |
| `HTTP_REQUEST` | WebView oturum cookie'lerini koruyarak session/QoD/inference JSON çağrılarını yapar |

## HLS → MP4 kabul kuralları

- Master playlist parse edilir.
- QoD başarılıysa `RESOLUTION` yüksekliği tam `1080`, QoD başarısızsa tam `240` olan varyant seçilir. Hedef varyant yoksa başka çözünürlük başarı gibi gösterilmez.
- Adaptive kaynak Android Media3 Transformer ile progressive MP4'e aktarılır.
- Kayıt uygulama-private `files/final_runs/<jobId>/video.mp4` yolunda tutulur.
- Varyant bant genişliği ve yayın süresiyle gerekli çalışma alanı hesaplanır; alt sınır 256 MiB'dir.
- Süre, dosya boyutu, segment sayısı ve SHA-256 hesaplanır.
- MP4 süresi beklenen yayın süresinin en az `%95`'i değilse kayıt reddedilir.
- Komut başlangıcından MP4 doğrulamasının bitimine kadar üst sınır 300 saniyedir.
- Kayıt foreground service ve partial wake lock ile uygulama arka plana alındığında etkin kalır. İşletim sistemi süreci tamamen öldürürse iş sessizce başarı sayılmaz; yeniden açılışta `RECORDING_INTERRUPTED` olur.

## ZIP ve Lifebox

- ZIP girdisi yalnız app-private alandaki doğrulanmış MP4 olabilir.
- `video.mp4` SHA-256 değeri ZIP öncesinde tekrar hesaplanıp kayıt sonucuyla karşılaştırılır.
- `video.mp4`, sıkıştırma veya yeniden kodlama yapılmadan `video.zip` içine eklenir; ardından ZIP tekrar açılıp tek girdinin adı, `STORED` yöntemi ve MP4 SHA-256 değeri yeniden doğrulanır.
- Android `FileProvider` geçici okuma yetkisi verir; dahili `file://` yolu dış uygulamalara açılmaz.
- Lifebox kuruluysa package/uygulama adı üzerinden hedeflenir; bulunamazsa kullanıcı paylaşım menüsünden seçer.
- UI'daki “paylaşım açıldı” durumu, chooser/uygulama açılışını ifade eder; Lifebox bulut yüklemesinin tamamlandığı anlamına gelmez.

## Video yükleme

- Dosya belleğe bütünüyle alınmaz; `ProgressRequestBody` üzerinden akış halinde gönderilir.
- `X-Flow-ID`, `X-Correlation-ID`, `X-Request-ID` ve `Idempotency-Key` korunur.
- Android WebView'in HttpOnly session cookie'si native OkHttp isteğine aktarılır.
- Geçici ağ hatasında aynı idempotency anahtarıyla en fazla üç kontrollü deneme yapılır.
- Yalnız `202 Accepted` ile `uploadId + jobId` birlikte bulunursa AI işi başlamış sayılır.
- Backend/video yüklemesi için 10 dakikalık çağrı sınırı kullanılır.
- Upload süresince aynı foreground data-sync service süreci etkin tutar ve bildirim ilerlemesini günceller.

## Number Verification ve QoD

- NV formu backend'e gider; backend 302 ile Open Gateway Authorization Code akışını yürütür.
- Backend doğrulama bitince `trafikyz://auth/callback` dönüşünü kullanır.
- Uygulama custom scheme'i yakalayıp yerel Akış ekranını `auth=callback` ile yeniden açar.
- `GET /session` Android native HTTP üzerinden çağrılır; kapı yalnız `authenticated && devicePhoneNumberVerified` ile açılır.
- Canlı QoD yalnız `providerHttpStatus: 201`, `qosStatus: REQUESTED`, `qosProfile: teknofest2026`, pozitif `duration` ve `sessionId` birlikteyse başarıdır. Başarısızlık streaming'i kilitlemez ve 240p yolunu açar.
- Akış sıfırlanırken mobil önce `DELETE /api/qod/sessions/:sessionId`, ardından logout çağrısını yapar. Geçersiz durumla birlikte session ID dönerse kaynak hemen temizlenir.
- Aynı sıfırlama, native `CLEANUP_RUN` ile önceki kayıt klasörünü kaldırır; böylece üç ardışık prova disk alanını ve eski dosyaları paylaşmaz.
- `client_secret`, token ve authorization code mobil kaynağa, APK'ya veya iz ekranına yazılmaz.

## Build ve dağıtım

Yerel build:

```bash
npm install
npm run android:release
```

Cihaz ön kontrolü, kurulum ve açılış:

```bash
npm run android:device:check
npm run android:device:install
```

`android:device:check` ADB bağlantısını, Android API seviyesini ve boş alanı doğrular. `android:device:install` APK SHA-256 değerini yazdırır, `adb install -r` ile kurar, paket kimliğini doğrular ve uygulamayı açar. Birden fazla cihaz bağlıysa `ANDROID_SERIAL=<seri>` kullanılmalıdır.

Takım imzası için `TRAFIK_YZ_RELEASE_STORE_FILE`, `TRAFIK_YZ_RELEASE_STORE_PASSWORD`, `TRAFIK_YZ_RELEASE_KEY_ALIAS` ve `TRAFIK_YZ_RELEASE_KEY_PASSWORD` yalnız güvenli build ortamında tanımlanıp `npm run android:release:signed` çalıştırılır. Config plugin, değerlerin dördü de varsa Gradle release signing'i takım anahtarına geçirir; `--signed` komutu eksik değerle debug imzaya sessizce düşmez.

GitHub'da `.github/workflows/android-prototype.yml`, `main` push veya manuel tetiklemede aynı release APK'yı Actions artefaktı yapar.

Varsayılan build `prototype` modundadır: NV/QoD/upload/AI simülasyonu korunurken Android medya hattı gerçektir. Final canlı build için:

```text
EXPO_PUBLIC_TRAFIK_YZ_MODE=live
EXPO_PUBLIC_API_BASE=http://FINAL_VM_IP:PORT/api
```

## Cihazda tamamlanması gereken doğrulamalar

Kaynak kodu ve CI build'i bu maddelerin fiziksel kanıtının yerini tutmaz. Final Android cihazı, gerçek SIM, yarışma hücresel ağı, Lifebox hesabı ve ekip backend'i geldiğinde aşağıdakiler çalıştırılmalıdır:

| Prova | Beklenen kanıt |
|---|---|
| Release APK çevrimdışı kurulum | APK tek başına açılır, ürün arayüzü gelir |
| Gerçek SIM + Wi-Fi kapalı NV | `devicePhoneNumberVerified: true` |
| QoD `201/REQUESTED` | 1080p varyant ve session ID |
| QoD timeout/500 | Akış kesilmeden 240p varyant |
| Tam HLS kayıt | Geçerli MP4, süre ≥ `%95`, toplam < 300 sn |
| ZIP/Lifebox round-trip | Lifebox'tan inen MP4 SHA-256 değeri aynı |
| 200 MB sınıfı upload | Bellek taşması yok, ilerleme ve `202/jobId` |
| Otomatik inference | `PROCESSING → DONE`, geçerli `results.json` |
| Üç ardışık canlı koşu | Eski flow/upload/job kimliği sızmıyor |

Son yarışma APK'sı prototip imzasıyla değil takımın korunan release anahtarıyla imzalanmalı; APK ve SHA-256 değeri çevrimdışı yedeklenmelidir.
