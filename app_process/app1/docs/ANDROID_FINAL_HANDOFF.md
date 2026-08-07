# Android Final APK · Teknik Devir

## Uygulanan durum

Android final katmanı `modules/trafik-yz-final/` altında yerel Expo modülü olarak uygulanmıştır. Release APK kendi `web/` kaynaklarını içinden açar; normal çalışmada bilgisayar, QR kodu veya ayrı frontend sunucusu gerekmez.

```text
TrafikYzFinalModule
├── AssetServer                 APK içindeki ürün arayüzü
├── HlsRecordingManager        master HLS → tam 240p/1080p → MP4
├── RecordingForegroundService arka planda kayıt/upload + bildirim
├── FileOperations             çift SHA kontrolü, STORED ZIP, Lifebox paylaşımı
├── CellularNetworkManager     varsayılan veri SIM'i, WebView/process ve OkHttp ağı
└── NetworkOperations          session HTTP, ilerlemeli multipart upload
```

Arayüz, native katmana `trafik-yz-native-v1` protokolüyle bağlanır. Uygulanan komutlar:

| Komut | Uygulama |
|---|---|
| `RESOLVE_HLS_VARIANT` | Master listeden istenen tam çözünürlükteki varyant URL'sini çözer |
| `RECORD_HLS` | Önceden çözülen aynı varyant URL'sini master listeye karşı doğrulayıp Media3 Transformer'ı başlatır |
| `GET_RECORDING_STATUS` | `CAPTURING / TRANSCODING / READY / FAILED`, ilerleme ve terminal dosya bilgisini döndürür |
| `CLEANUP_RUN` | Aktif Transformer işini iptal edip yalnız ilgili app-private MP4/ZIP klasörünü siler |
| `PREPARE_LIFEBOX_ARCHIVE` | MP4'ü yeniden kodlamadan `ZipEntry.STORED` ile ZIP'e alır |
| `SHARE_ARCHIVE` | Lifebox'ı hedefler veya güvenli Android paylaşım menüsünü açar |
| `UPLOAD_VIDEO` | Dosyayı 64 KiB parçalarla multipart gönderir ve ilerleme olayı üretir |
| `HTTP_REQUEST` | WebView oturum cookie'lerini koruyarak session/QoD/inference JSON çağrılarını yapar |
| `ACQUIRE_CELLULAR_NETWORK` | Galaxy S25'in varsayılan mobil veri SIM'ini ister ve bütün final sürecini bu ağa bağlar |
| `RELEASE_CELLULAR_NETWORK` | Akış sıfırlanırken hücresel process bağını kaldırır |

## HLS → MP4 kabul kuralları

- Master playlist parse edilir.
- QoD başarılıysa tam `RESOLUTION=1920x1080` seçilir. QoD başarısızsa kayıt kilitli kalır; kullanıcı açıkça düşük kaliteyle devam etmeyi onaylarsa tam `RESOLUTION=426x240` seçilir. Hedef varyant yoksa başka çözünürlüğe sessizce geçilmez.
- Oynatıcı ve kayıt aynı çözümlenmiş varyant URL'sini kullanır; native katman URL'yi master listeye karşı yeniden doğrular.
- Adaptive kaynak Android Media3 Transformer ile progressive MP4'e aktarılır.
- Kayıt uygulama-private `files/final_runs/<jobId>/video.mp4` yolunda tutulur.
- Varyant bant genişliği ve yayın süresiyle gerekli çalışma alanı hesaplanır; alt sınır 256 MiB'dir.
- Süre, dosya boyutu, segment sayısı ve SHA-256 hesaplanır.
- QoD penceresi 300 saniye, final MP4 süresi 113,92 saniyedir. MP4 süre/çözünürlük/ses/A-V toleransları dışındaysa kayıt reddedilir.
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
- Backend'in Number Verification sonrası verdiği kısa ömürlü mobil access token tüm `/api/v1/...` çağrılarında `Authorization: Bearer ...` olarak taşınır; kalıcı depoya veya iz kayıtlarına yazılmaz.
- Android WebView'in HttpOnly session cookie'si native OkHttp isteğine aktarılır.
- Canlı build'de WebView Number Verification yönlendirmesi ile OkHttp/HLS/upload aynı hücresel `Network` üzerinde tutulur; DNS de aynı ağ üzerinden çözülür.
- Geçici ağ hatasında aynı idempotency anahtarıyla en fazla üç kontrollü deneme yapılır.
- Yalnız `202 Accepted` ile `uploadId + jobId` birlikte bulunursa AI işi başlamış sayılır.
- Backend/video yüklemesi için 10 dakikalık çağrı sınırı kullanılır.
- Upload süresince aynı foreground data-sync service süreci etkin tutar ve bildirim ilerlemesini günceller.

## Number Verification ve QoD

- NV formu backend'e gider; backend 302 ile Open Gateway Authorization Code akışını yürütür.
- Backend doğrulama bitince `trafikyz://auth/callback` dönüşünü kullanır.
- Uygulama custom scheme'i yakalayıp yerel Akış ekranını `auth=callback` ile yeniden açar.
- `prompt=none` davranışı `EXPO_PUBLIC_NV_PROMPT_NONE` ile açılıp kapatılır; Number Verification başlatma isteğine yalnız etkinse eklenir.
- `GET /api/v1/session` Android native HTTP üzerinden çağrılır; kapı yalnız `authenticated && devicePhoneNumberVerified` ile açılır.
- Canlı QoD yalnız `providerHttpStatus: 201`, `qosStatus: REQUESTED` veya `AVAILABLE`, `qosProfile: teknofest2026`, 300 saniyelik `duration` ve `sessionId` birlikteyse başarıdır.
- QoD `401` döndürürse mobil token geçersizleştirilir, Number Verification otomatik bir kez yenilenir ve aynı QoD isteği yalnız bir kez tekrarlanır. İkinci `401` döngü oluşturmaz.
- QoD başarısızlığında HLS ve kayıt kilitli kalır. Yalnız kullanıcının “QoD olmadan düşük kaliteyle devam et” onayı 426×240 yolunu açar.
- Akış sıfırlanırken mobil önce `DELETE /api/v1/qod/sessions/:sessionId`, ardından logout çağrısını yapar. Geçersiz durumla birlikte session ID dönerse kaynak hemen temizlenir.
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

Repo kökündeki `.github/workflows/android-app.yml`, `feature/app` push veya manuel tetiklemede zorunlu canlı yapılandırmayla final APK'yı Actions artefaktı yapar.

Standart `npm run android:release` build'i `live` modundadır ve `/api/v1` adresi olmadan başlamaz. Backend bağımsız prova için ayrıca `npm run android:release:prototype` kullanılabilir. Canlı build örneği:

```text
EXPO_PUBLIC_TRAFIK_YZ_MODE=live
EXPO_PUBLIC_REQUIRE_CELLULAR=true
EXPO_PUBLIC_BLOCK_WIFI_DURING_NV=true
EXPO_PUBLIC_API_BASE=http://FINAL_VM_IP:PORT/api/v1
EXPO_PUBLIC_AUTH_START_URL=http://FINAL_VM_IP:PORT/api/auth/number-verification
EXPO_PUBLIC_NV_PROMPT_NONE=false
EXPO_PUBLIC_QOD_DURATION_SECONDS=300
EXPO_PUBLIC_RECORDING_DURATION_SECONDS=113.92
```

## Cihazda tamamlanması gereken doğrulamalar

Kaynak kodu ve CI build'i bu maddelerin fiziksel kanıtının yerini tutmaz. Final Android cihazı, gerçek SIM, yarışma hücresel ağı, Lifebox hesabı ve ekip backend'i geldiğinde aşağıdakiler çalıştırılmalıdır:

| Prova | Beklenen kanıt |
|---|---|
| Release APK çevrimdışı kurulum | APK tek başına açılır, ürün arayüzü gelir |
| Gerçek SIM + Wi-Fi kapalı NV | `devicePhoneNumberVerified: true` |
| QoD `201/REQUESTED` veya `AVAILABLE` | Tam 1920×1080 varyant ve session ID |
| QoD `401` | Otomatik NV ve yalnız bir QoD tekrarı |
| QoD timeout/500 | Kayıt kilitli; açık kullanıcı onayından sonra tam 426×240 |
| HLS kayıt | Oynatıcıyla aynı varyant URL'si, 113,92 sn geçerli MP4, A/V Δ ≤ 0,5 sn, toplam < 300 sn |
| ZIP/Lifebox round-trip | Lifebox'tan inen MP4 SHA-256 değeri aynı |
| 200 MB sınıfı upload | Bellek taşması yok, ilerleme ve `202/jobId` |
| Otomatik inference | `PROCESSING → DONE`, geçerli `results.json` |
| Üç ardışık canlı koşu | Eski flow/upload/job kimliği sızmıyor |

Son yarışma APK'sı prototip imzasıyla değil takımın korunan release anahtarıyla imzalanmalı; APK ve SHA-256 değeri çevrimdışı yedeklenmelidir.
