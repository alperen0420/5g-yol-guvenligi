# Trafik YZ · Mobil Uygulama

Trafik YZ, Teknofest 2026 final senaryosundaki Number Verification, Quality-on-Demand, adaptif HLS kaydı, Lifebox paylaşımı, video aktarımı ve yapay zekâ sonuç akışını tek mobil uygulamada birleştirir. Mevcut arayüz ve navigasyon korunurken Android final zinciri `modules/trafik-yz-final/` içindeki yerel modülle tamamlanmıştır.

## Çalışma modları

| Mod | NV / QoD / AI | HLS → MP4 / ZIP / paylaşım | Amaç |
|---|---|---|---|
| `mock` | Simüle | Simüle | Tarayıcı ve hızlı arayüz geliştirme |
| `prototype` | Simüle | **Gerçek Android native** | Backend/model hazır değilken cihaz prototipi |
| `live` | **Gerçek backend + Open Gateway** | **Gerçek Android native** | Final cihazı ve canlı demo |

Final release yalnız `EXPO_PUBLIC_TRAFIK_YZ_MODE=live` açıkça verildiğinde ve `/api/v1` ile biten gerçek backend adresi ile digest-sabitli Docker kimliği sağlandığında başlar. Backend olmadan cihaz provası için açıkça adlandırılmış `android:release:prototype` komutu ayrıca korunur.

## Gerekenler

- Node.js `20.19.4` veya daha yeni
- Android Studio, Android SDK ve Java 17
- Android 7.0 veya daha yeni test cihazı
- Final prova için Samsung Galaxy S25 (`SM-S931*`), Android API 35+, takılı ve mobil veriye atanmış operatör SIM'i

## Geliştirme

```bash
npm install
npm run android
```

Bu komut custom Android binary'sini derler ve cihaza yükler. Günlük arayüz geliştirmesinde yerel frontend sunucusuyla birlikte çalışmak için ayrıca `npm start` kullanılabilir.

## Kurulabilir canlı ve prototip APK

Canlı APK:

```bash
npm run android:release
```

Bu komut için canlı mod, `EXPO_PUBLIC_API_BASE=https://.../api/v1` ve Docker digest değişkenleri zorunludur; çıktı `dist/trafik-yz-final-release.apk` olur.

Backend gerektirmeyen prototip APK:

```bash
npm run android:release:prototype
```

Komut sırasıyla TypeScript/test kontrolünü, Android prebuild'i ve release derlemesini çalıştırır. Çıktı:

```text
dist/trafik-yz-prototype-release.apk
```

Backend olmadan gerçek 240p fallback kaydını cihazda sınamak için ikinci APK:

```bash
npm run android:release:qod-fallback
```

Bu build yalnız prototip QoD sonucunu bilinçli olarak başarısız yapar; tasarım ve native medya kodu aynıdır. Çıktı `dist/trafik-yz-prototype-qod-fallback-release.apk` olur. Normal prototip build gerçek native kaydı tam 1080p, fallback build ise tam 240p varyantla çalıştırır.

Repo kökündeki `.github/workflows/android-app.yml`, `feature/app` push'unda veya manuel tetiklemede yalnız canlı final APK'yı ve `SHA256SUMS.txt` dosyasını üretir. Workflow; API adresi, digest ile sabitlenmiş Docker referansı ve SHA-256 repository variable'ları eksikse durur. Varsayılan release imzası sideload içindir; yarışma öncesinde takımın korunan release anahtarıyla imzalanmalıdır.

Takım keystore'u hazır olduğunda kaynak değiştirmeden imzalı APK üretilebilir. Keystore veya parolaları repoya koymayın:

```text
TRAFIK_YZ_RELEASE_STORE_FILE=<keystore dosyasının yolu>
TRAFIK_YZ_RELEASE_STORE_PASSWORD=<store parolası>
TRAFIK_YZ_RELEASE_KEY_ALIAS=<alias>
TRAFIK_YZ_RELEASE_KEY_PASSWORD=<key parolası>
```

```bash
npm run android:release:signed
```

Eksik değişken veya bulunamayan keystore varsa build başlamadan durur. Standart imzalı komut canlı profilde `dist/trafik-yz-final-signed-release.apk` üretir.

Fiziksel Android cihaza otomatik ön kontrol, kurulum ve açılış:

```bash
npm run android:device:check
npm run android:device:install
```

Galaxy S25 + SIM özel kontrolü:

```bash
npm run android:s25:check
npm run android:s25:install
npm run android:s25:qualify -- dist/trafik-yz-final-release.apk
```

Bu kontrol model/API seviyesini, SIM durumunu, mobil veriyi, uçak modunu ve boş alanı doğrular. Ayrıntılı final ayarı: [`docs/SAMSUNG_S25_SIM_KURULUM.md`](docs/SAMSUNG_S25_SIM_KURULUM.md).

İkinci komut varsayılan olarak `dist/trafik-yz-final-release.apk` dosyasını kurar, paket kimliğini ve çalışan süreci doğrular, APK SHA-256 değerini yazdırır. Başka bir APK için `node scripts/device-rehearsal.mjs /tam/yol/uygulama.apk` kullanılabilir. Birden fazla cihaz bağlıysa `ANDROID_SERIAL` tanımlanmalıdır.

## Canlı moda geçiş

Build ortamında aşağıdaki genel değerleri tanımlayın. Open Gateway `client_secret`, access token veya authorization code APK'ya konmaz; yalnız backend'de kalır.

```text
EXPO_PUBLIC_TRAFIK_YZ_MODE=live
EXPO_PUBLIC_REQUIRE_CELLULAR=true
EXPO_PUBLIC_BLOCK_WIFI_DURING_NV=true
EXPO_PUBLIC_API_BASE=https://FINAL_BACKEND_ADRESI/api/v1
EXPO_PUBLIC_AUTH_START_URL=https://FINAL_BACKEND_ADRESI/api/auth/number-verification
EXPO_PUBLIC_NV_PROMPT_NONE=false
EXPO_PUBLIC_QOD_DURATION_SECONDS=300
EXPO_PUBLIC_RECORDING_DURATION_SECONDS=113.92
EXPO_PUBLIC_DOCKER_IMAGE_NAME=teknofest-2026/trafik-yz@sha256:<64-karakter-digest>
EXPO_PUBLIC_DOCKER_IMAGE_SHA256=sha256:<aynı-64-karakter-digest>
```

Ardından yeniden `npm run android:release` çalıştırın. `EXPO_PUBLIC_API_BASE`, final Android cihazının **mobil internetinden** erişilebilen mutlak `http://` veya `https://` adresi olmalıdır. Canlı build eksik/yerel API adresiyle başlamaz.

## Android final zinciri

- Uygulama arayüzü APK içine paketlenir; bilgisayar veya ayrı frontend sunucusu gerekmez.
- Canlı mod, WebView yönlendirmesi dahil bütün final akışını Android'in varsayılan mobil veri SIM'ine bağlar; Wi-Fi açıksa NV başlamadan bloklar.
- Mobil veri/SIM kullanılamıyorsa `CELLULAR_NETWORK_UNAVAILABLE` ile açık hata verir. Telefon numarasını okumak için tehlikeli Android izni istemez.
- Galaxy S25 kamera deliği, yuvarlatılmış köşeleri ve hareket çubuğu React Native inset değerleriyle WebView CSS'ine aktarılır; ana dokunma hedefleri en az 48 dp'dir.
- QoD `REQUESTED` veya `AVAILABLE` ise master HLS içindeki **tam 1920×1080** seçilir. QoD başarısızsa kayıt kilitli kalır; kullanıcı açıkça onay verirse **tam 426×240** fallback hazırlanır.
- Oynatıcı ve kayıt aynı çözümlenmiş varyant URL'sini kullanır; native katman URL ve çözünürlüğü master listeye karşı yeniden doğrular.
- Android Media3 Transformer, 300 saniyelik QoD penceresi içinden tam 113,92 saniyeyi kırpıp uygulama-private storage içinde `video.mp4` olarak dışa aktarır.
- Kayıt Android foreground service + wake lock ile, büyük dosya yüklemesi ise foreground data-sync service ile uygulama arka plana alınsa da etkin tutulur.
- Seçilen varyantın bant genişliğine göre gerekli disk alanı önceden hesaplanır; en az 256 MiB çalışma alanı olmadan kayıt başlamaz.
- MP4 boyutu, 113,92 saniyelik süresi, gerçek çözünürlüğü, segment sayısı, ses izi, A/V süre farkı, SHA-256 değeri ve 300 saniye cihaz sınırı doğrulanır.
- MP4 yeniden kodlanmadan `ZipEntry.STORED` ile `video.zip` içine alınır.
- ZIP oluşturulmadan önce MP4 SHA-256 yeniden hesaplanır; ZIP tekrar açılıp içindeki tek MP4'ün SHA-256 değeri ikinci kez karşılaştırılır.
- Lifebox kuruluysa doğrudan hedeflenir; değilse Android paylaşım menüsü açılır.
- MP4, belleğe tamamen alınmadan multipart olarak backend'e gönderilir; Bearer oturumu, cookie, korelasyon kimlikleri ve `Idempotency-Key` korunur.
- Upload öncesinde backend `/api/v1/build-info` ile Docker repo digest'ini kanıtlar; APK'ya gömülü digest eşleşmezse upload ve AI başlatılmaz.
- Backend'in `202 Accepted` yanıtındaki `jobId` sorgulanır; tamamlanan `results.json` şema kontrolünden sonra uygulamada gösterilir.
- Canlı QoD yalnız backend `providerHttpStatus: 201`, `qosStatus: REQUESTED/AVAILABLE`, `qosProfile: teknofest2026`, tam 300 saniyelik `duration` ve `sessionId` döndürürse başarılı sayılır. 401'de NV otomatik yenilenir ve QoD yalnız bir kez tekrarlanır. Sıfırlamada aktif QoD oturumu idempotent `DELETE /api/v1/qod/sessions/:id` ile yerel oturumdan temizlenir.
- Akış sıfırlanırken aktif native iş iptal edilir ve yalnız ilgili `final_runs/<recordingJobId>` klasöründeki eski MP4/ZIP silinir; üç prova cihaz depolamasında birikmez.

## Kontroller

```bash
npm run check
npm run android:prebuild
npx expo export --platform android
```

Testler NV geçiş kapısını, 401 sonrası tek seferlik yeniden doğrulamayı, QoD `201/REQUESTED/AVAILABLE/300 sn` doğrulamasını, açık 240p fallback onayını, tam 426×240/1920×1080 seçimini, aynı oynatıcı–kayıt URL'sini, 113,92 saniyelik MP4'ü, A/V doğrulamasını, Docker digest kilidini, idempotent upload'ı, üç ardışık final provasını, native kaynak sözleşmesini, geçiş animasyonunu ve yakınlaştırma engelini kapsar.

## Önemli dosyalar

- `src/screens/AppScreen.tsx`: WebView, native komut köprüsü ve Open Gateway dönüşü
- `modules/trafik-yz-final/`: Android Media3, ZIP, Lifebox, HTTP ve upload uygulaması
- `web/js/final/`: final durum makinesi ve sonuç şeması
- `web/runtime-config.js`: tarayıcı varsayılanları; Android build ayarları bunun üzerine güvenli biçimde yazılır
- `docs/API_CONTRACT.md`: mobil–backend sözleşmesi
- `docs/FINAL_V4_ACCEPTANCE.md`: P0/P1/P2 maddelerinin kod, test ve fiziksel cihaz kabul kapıları
- `docs/FINAL_CANLI_DEMO_PROVASI.md`: yedi maddelik cihaz prova planı
- `docs/BACKEND_HARIC_MOBIL_TAMAMLAMA.md`: backend beklenirken iki APK ve fiziksel mobil kabul adımları
- `docs/ANDROID_FINAL_HANDOFF.md`: native uygulama ayrıntıları ve kalan cihaz doğrulamaları
