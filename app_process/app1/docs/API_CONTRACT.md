# Trafik YZ · Final Mobil–Backend API Sözleşmesi

Bu sözleşme, resmî final senaryosu ve 3 Ağustos final toplantısına göre mobil uygulama, backend ve AI imajı arasındaki sınırı tanımlar.

> Kritik mimari kural: HLS yayını backend tarafından değil, yarışma cihazındaki mobil uygulama tarafından kaydedilir. Mobil katman yayını MP4'e dönüştürür, `video.mp4` dosyasını hem ZIP olarak Lifebox'a paylaşır hem de gerçek dosya olarak backend'e yükler.

## 1. Çalışma zamanı ayarları

```js
window.TRAFIK_YZ_CONFIG = {
  mode: "live",
  useMock: false,
  useNativeMedia: true,
  requireCellular: true,
  blockWifiDuringVerification: true,
  apiBase: "https://backend.example/api/v1",
  authStartUrl: "https://backend.example/api/auth/number-verification",
  authReturnUrl: "trafikyz://auth/callback",
  numberVerificationPrompt: "none",
  hlsUrl: "https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8",
  streamFallback: "assets/road-demo.mp4",
  requestTimeoutMs: 15000,
  nativeOperationTimeoutMs: 330000,
  uploadTimeoutMs: 600000,
  pollIntervalMs: 2000,
  qodDurationSeconds: 300,
  recordingDurationSeconds: 113.92,
  recordingDeadlineSeconds: 300,
  dockerImageName: "teknofest-2026/trafik-yz:final",
  dockerImageSha256: "gercek-sha256"
};
```

Release cihazında `apiBase`, Android cihazdan erişilebilen mutlak final VM adresi olmalıdır. `requestTimeoutMs` küçük JSON çağrıları içindir. Büyük video aktarımında kullanılamaz; mobil yükleme için ayrı `uploadTimeoutMs` uygulanır.

`requireCellular: true` olduğunda Android uygulaması Number Verification yönlendirmesinden başlayıp HLS ve upload tamamlanana kadar süreci varsayılan mobil veri SIM'ine bağlar. Canlı varsayılanda Wi-Fi açıksa NV başlamadan `WIFI_MUST_BE_DISABLED` hatası verilir; mobil veri yoksa hücresel ağ hatası gösterilir. Akış sıfırlandığında ağ bağı kaldırılır.

## 2. Korelasyon ve idempotency

Her çalıştırma boyunca aşağıdaki üstbilgiler korunur:

- `X-Flow-ID`: NV → QoD → kayıt → yükleme → AI → sonuç zincirinin ortak kimliği.
- `X-Correlation-ID`: dağıtık log korelasyonu.
- `X-Request-ID`: her istek için benzersiz kimlik.
- `Idempotency-Key`: QoD ve video yükleme gibi tekrarlanabilir yazma işlemleri için sabit anahtar.

Backend aynı `Idempotency-Key` ile gelen tekrarda ikinci bir QoD oturumu veya AI işi başlatmamalıdır.

## 3. Number Verification

### `POST /api/auth/number-verification`

İçerik türü: `application/x-www-form-urlencoded`

```text
phoneNumber=+905390000020
flowId=flow_...
correlationId=corr_...
returnUrl=trafikyz://auth/callback
prompt=none
```

Backend aşağıdaki Authorization Code akışını yürütür:

1. Open Gateway `/oauth2/authorize` adresine yönlendirir.
2. `state` değerini üretir ve callback'te doğrular.
3. Yetkilendirme kodunu backend callback'inde alır.
4. Token isteğinde `client_id:client_secret` değerini HTTP Basic Authentication ile gönderir.
5. `POST /number-verification/v1/verify` çağrısını yapar.
6. Yalnızca `devicePhoneNumberVerified: true` sonucunda güvenli oturum oluşturur.

Zorunlu scope'lar:

```text
openid
dpv:FraudPreventionAndDetection#number-verification:verify
dpv:RequestedServiceProvision#quality-on-demand:sessions:create
```

`prompt=none`, `EXPO_PUBLIC_NV_PROMPT_NONE=true` ile açılan ayarlanabilir özelliktir. Operatör testinde kabul edilmezse `false` yapılarak form alanından tamamen çıkarılır.

Open Gateway `client_secret`, access token, ID token ve authorization code mobil uygulamaya veya loglara yazılmaz.

### `GET /api/v1/session`

```json
{
  "authenticated": true,
  "devicePhoneNumberVerified": true,
  "phoneNumber": "+905390000020",
  "maskedMsisdn": "+90 5•• ••• •• 20",
  "flowId": "flow_...",
  "correlationId": "corr_...",
  "accessToken": "backend-tarafindan-uretilen-kisa-omurlu-mobil-token"
}
```

Mobil kapı yalnızca `authenticated` ve `devicePhoneNumberVerified` birlikte `true` olduğunda açılır. Buradaki `accessToken`, Open Gateway token'ı değil, backend'in mobil API'leri için verdiği kısa ömürlü Bearer token'dır; yalnız bellekte tutulur.

`GET /api/v1/session` güvenli cookie üzerinden bu token'ı başlatan tek istisnadır. Başarılı NV oturumundan sonra QoD oluşturma/silme, upload, AI iş durumu, sonuç ve logout dahil tüm `/api/v1/...` çağrıları `Authorization: Bearer <backend-mobile-access-token>` ister. Token URL'ye, kalıcı depoya veya uygulama izlerine yazılmaz.

## 4. Quality-on-Demand

### `POST /api/v1/qod/sessions`

```http
Authorization: Bearer <backend-mobile-access-token>
```

Mobil isteği:

```json
{ "duration": 300 }
```

Backend'in Open Gateway'e göndereceği gövde:

```json
{
  "duration": 300,
  "applicationServer": { "ipv4Address": "0.0.0.0/0" },
  "qosProfile": "teknofest2026"
}
```

Mobil yanıtı:

```json
{
  "sessionId": "qod_...",
  "qosStatus": "REQUESTED",
  "providerHttpStatus": 201,
  "duration": 300,
  "qosProfile": "teknofest2026"
}
```

`providerHttpStatus`, backend'in Open Gateway'den gerçekten aldığı durum kodudur; mobil endpoint'in kendi HTTP `200` yanıtı değildir. Uygulama yalnız `providerHttpStatus: 201`, `qosStatus: REQUESTED` **veya** `AVAILABLE`, `qosProfile: teknofest2026`, istenen değerle aynı `duration` (finalde 300) ve dolu `sessionId` birlikte geldiğinde QoD'yi başarılı kabul eder. `UNAVAILABLE`, süre uyuşmazlığı ve beklenmeyen durumlar başarısızdır. Bu durumda kayıt kilitli kalır; kullanıcı ayrıca **“QoD olmadan düşük kaliteyle devam et”** seçeneğini onaylarsa tam 426×240 varyant hazırlanır.

QoD çağrısı `401`, `REAUTH_REQUIRED`, `AUTHENTICATION_REQUIRED` veya `UNAUTHENTICATED` döndürürse mobil Number Verification akışını otomatik yeniden başlatır. Başarılı callback sonrasında aynı QoD isteği yalnız bir kez tekrar edilir; ikinci 401 döngüye girmez.

### `DELETE /api/v1/qod/sessions/:sessionId`

Akış sıfırlandığında backend ilgili Open Gateway QoD kaynağını siler. Başarılı yanıt `204 No Content` veya aşağıdaki JSON olabilir:

```json
{ "deleted": true }
```

Silme idempotent olmalıdır; zaten sona ermiş/bulunamayan oturum yeniden sıfırlamayı engellememelidir. Mobil bu çağrıyı backend oturumunu kapatmadan önce yapar. Böylece üç ardışık canlı koşuda eski QoD kaynağı yeni akışla çakışmaz.

## 5. Android native kayıt köprüsü

Tarayıcıdaki mock servis bu bölümü simüle eder. Android uygulaması WebView ile native katman arasında `trafik-yz-native-v1` protokolünü uygular. Protokol `modules/trafik-yz-final/` altında uygulanmıştır.

| Komut | Girdi | Beklenen çıktı |
|---|---|---|
| `RESOLVE_HLS_VARIANT` | Master HLS URL ve `1080p`/`240p` | Tam çözünürlüklü varyant URL, bitrate ve segment bilgisi |
| `RECORD_HLS` | Çözülen varyant URL'si, master URL, tam çözünürlük, `expectedDurationSeconds: 113.92`, `deadlineSeconds: 300` | Hemen `jobId`; aynı URL doğrulanınca kayıt cihazda başlar |
| `GET_RECORDING_STATUS` | `jobId` | `CAPTURING / TRANSCODING / READY / FAILED`, ilerleme |
| `CLEANUP_RUN` | `jobId` | aktif işi iptal eder; yalnız ilgili app-private MP4/ZIP klasörünü siler |
| `PREPARE_LIFEBOX_ARCHIVE` | yerel MP4 URI ve SHA-256 | yeniden kodlama yapmadan `video.zip` |
| `SHARE_ARCHIVE` | ZIP URI | Android paylaşım menüsü |
| `UPLOAD_VIDEO` | MP4 URI, `/api/v1/uploads`, Bearer, `networkPolicy` ve korelasyon alanları | yükleme ilerlemesi ve backend'in `202` yanıtı |
| `HTTP_REQUEST` | mutlak `/api/v1/...` URL'si, Bearer, yöntem, JSON, `networkPolicy` ve korelasyon başlıkları | WebView cookie'lerini de koruyan session/QoD/inference yanıtı |
| `ACQUIRE_CELLULAR_NETWORK` | 5–30 sn zaman aşımı | Varsayılan veri SIM'ine bağlı hücresel ağ bilgisi |
| `RELEASE_CELLULAR_NETWORK` | — | Process ağ bağını güvenle kaldırır |

Kayıt tamamlandığında native katman şu veriyi döndürür:

```json
{
  "jobId": "rec_...",
  "status": "READY",
  "progress": 100,
  "fileName": "video.mp4",
  "fileUri": "file:///.../video.mp4",
  "fileSizeBytes": 68700000,
  "sha256": "64-karakter-hex",
  "durationSeconds": 113.92,
  "segmentCount": 56,
  "completedWithinDeadline": true
}
```

Uygulama master M3U8'i gerçek HLS olarak işler. QoD başarılıysa tam `RESOLUTION=1920x1080`; kullanıcı fallback'i onayladıysa tam `RESOLUTION=426x240` aranır. Çözülen varyant URL'si önce oynatıcıya, sonra değişmeden native kayda verilir; native katman master listeyi yeniden doğrulayıp URL farklıysa kaydı reddeder. Hedef çözünürlük yoksa başka varyanta sessizce geçilmez. Media3 çıktısı 300 saniyelik QoD penceresi içinden 113,92 saniyede kırpılır; MP4 süresi, çözünürlüğü, ses izi ve A/V süre farkı yeniden doğrulanır.

## 6. Lifebox bütünlüğü

Native katman `video.mp4` dosyasını yeniden sıkıştırmadan ZIP içine alır:

```json
{
  "fileName": "video.zip",
  "fileUri": "file:///.../video.zip",
  "fileSizeBytes": 68702048,
  "sha256": "mp4-dosyasinin-sha256-degeri"
}
```

Lifebox'a ham galeri videosu değil ZIP dosyası paylaşılır. Bu, platformun videoyu yeniden kodlayıp çözünürlüğü düşürmesini engeller.

## 7. Gerçek video yükleme ve otomatik AI tetikleme

### `GET /api/v1/build-info`

Upload öncesinde Bearer oturumuyla çağrılır. `imageReference`, `imageDigest`, `digestPinned=true` ve `digestVerified=true` alanları zorunludur. Mobil, `imageDigest` değerini APK içine gömülen SHA-256 ile karşılaştırır; eşleşme yoksa upload ve inference başlamaz.

### `POST /api/v1/uploads`

İçerik türü: `multipart/form-data`

```http
Authorization: Bearer <backend-mobile-access-token>
```

| Alan | Tür | Açıklama |
|---|---|---|
| `video` | dosya | Gerçek `video.mp4` ikili verisi |
| `sha256` | metin | Mobilde hesaplanan 64 karakterli özet |
| `durationSeconds` | sayı | Kaydedilen video süresi |
| `flowId` | metin | Ortak akış kimliği |
| `correlationId` | metin | Log korelasyonu |

Backend yükleme sırasında:

1. Dosyayı geçici bir yola stream eder; belleğe tamamen almaz.
2. Boyut ve SHA-256 değerini doğrular.
3. Dosyayı atomik olarak `/app/data/input/video.mp4` yoluna taşır.
4. **Aynı nihai Docker imajını** otomatik tetikler.
5. Mobil uygulamaya hemen `202 Accepted` döner.

```json
{
  "accepted": true,
  "status": "PROCESSING",
  "uploadId": "upload_...",
  "jobId": "ai_..."
}
```

Mobil yükleme katmanı ilerleme yüzdesi üretmeli, bağlantı koparsa aynı `Idempotency-Key` ile güvenli yeniden deneme yapmalıdır. Reverse proxy/body-size ve timeout ayarları en az 200 MB dosyada prova edilmelidir.

## 8. Inference ve sonuç

### `GET /api/v1/ai/jobs/{jobId}`

```http
Authorization: Bearer <backend-mobile-access-token>
```

```json
{ "jobId": "ai_...", "status": "PROCESSING", "progress": 58 }
```

Terminal durumları:

```json
{ "jobId": "ai_...", "status": "DONE", "progress": 100 }
```

```json
{ "jobId": "ai_...", "status": "FAILED", "message": "Jüriye gösterilebilecek güvenli hata" }
```

Her inference en geç 10 dakika içinde bitmelidir. Backend imajı şu sabit yollarla çalıştırır:

```text
/app/data/input/video.mp4
/app/data/output/results.json
```

### `GET /api/v1/ai/jobs/{jobId}/results`

Standart `results.json` değiştirilmeden döndürülür:

```json
{
  "video_id": "video.mp4",
  "arac_bilgisi": {
    "tip": "suv",
    "plaka": "34TC8532",
    "renk": "siyah",
    "confidence_score": 1.0
  },
  "tespitler": [
    {
      "zaman_saniye": 0.89,
      "kategori": "sofor_eylemi",
      "etiket": "esneme",
      "confidence_score": 1.0
    }
  ]
}
```

Zaman damgası tek başına UI kimliği değildir; aynı saniyedeki birden fazla doğru tespit korunur.

## 9. Docker bütünlüğü ve deterministik çıktı

- İmaj adı `teknofest-2026/` ile başlar.
- 7 Ağustos 21.00'dan sonra imaj değiştirilmez.
- SHA-256 parmak izi kayıt altına alınır.
- Canlı demo ve hakem değerlendirmesi aynı imajı kullanır.
- Aynı `video.mp4` + aynı imaj, aynı `results.json` üretmelidir.
- VM'de yalnızca tek nihai Docker imajı bırakılır.
- Hakem çalıştırmasında `EXECUTION COMPLETED – status: SUCCESS` görülmelidir.

## 10. Güvenli hata biçimi

```json
{
  "code": "MACHINE_READABLE_CODE",
  "message": "Jüri demosunda gösterilebilecek güvenli hata metni"
}
```

Token, authorization code, `client_secret`, stack trace, dahili dosya yolu veya kişisel veri frontend'e döndürülmez.
