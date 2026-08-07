# Trafik YZ · Mobil Uygulama

Trafik YZ, Teknofest 2026 final senaryosundaki Number Verification, Quality-on-Demand, adaptif HLS kaydı, Lifebox paylaşımı, video aktarımı ve yapay zekâ sonuç akışını tek mobil uygulamada birleştirir. Mevcut arayüz ve navigasyon korunurken Android final zinciri `modules/trafik-yz-final/` içindeki yerel modülle tamamlanmıştır.

## Çalışma modları

| Mod | NV / QoD / AI | HLS → MP4 / ZIP / paylaşım | Amaç |
|---|---|---|---|
| `mock` | Simüle | Simüle | Tarayıcı ve hızlı arayüz geliştirme |
| `prototype` | Simüle | **Gerçek Android native** | Backend/model hazır değilken cihaz prototipi |
| `live` | **Gerçek backend + Open Gateway** | **Gerçek Android native** | Final cihazı ve canlı demo |

Release build varsayılan olarak `prototype` modundadır. Böylece backend ekibi çalışırken cihaz tarafında gerçek HLS→MP4, SHA-256, ZIP ve Lifebox paylaşımı denenebilir. Canlı moda geçiş yalnız ortam yapılandırmasıyla yapılır; ekran kodu değiştirilmez.

## Gerekenler

- Node.js `20.19.4` veya daha yeni
- Android Studio, Android SDK ve Java 17
- Android 7.0 veya daha yeni test cihazı

## Geliştirme

```bash
npm install
npm run android
```

Bu komut custom Android binary'sini derler ve cihaza yükler. Günlük arayüz geliştirmesinde yerel frontend sunucusuyla birlikte çalışmak için ayrıca `npm start` kullanılabilir.

## Kurulabilir prototip APK

```bash
npm run android:release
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

GitHub'a push yapıldığında `.github/workflows/android-prototype.yml` normal prototip APK'sını ve `SHA256SUMS.txt` dosyasını artefakt olarak ekler. Actions ekranından manuel çalıştırırken `qod_scenario: failure` seçilirse 240p fallback APK'sı üretilir. Varsayılan release imzası yalnız prototip/sideload içindir; yarışma öncesinde takımın korunan release anahtarıyla imzalanmalıdır.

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

Eksik değişken veya bulunamayan keystore varsa build başlamadan durur. Prototip modunda çıktı `dist/trafik-yz-prototype-signed-release.apk`, daha sonra `EXPO_PUBLIC_TRAFIK_YZ_MODE=live` ile çıktı `dist/trafik-yz-final-signed-release.apk` olur.

Fiziksel Android cihaza otomatik ön kontrol, kurulum ve açılış:

```bash
npm run android:device:check
npm run android:device:install
```

İkinci komut `dist/trafik-yz-prototype-release.apk` dosyasını kurar, paket kimliğini ve çalışan süreci doğrular, APK SHA-256 değerini yazdırır. Başka bir APK için `node scripts/device-rehearsal.mjs /tam/yol/uygulama.apk` kullanılabilir. Birden fazla cihaz bağlıysa `ANDROID_SERIAL` tanımlanmalıdır.

## Canlı moda geçiş

Build ortamında aşağıdaki genel değerleri tanımlayın. Open Gateway `client_secret`, access token veya authorization code APK'ya konmaz; yalnız backend'de kalır.

```text
EXPO_PUBLIC_TRAFIK_YZ_MODE=live
EXPO_PUBLIC_API_BASE=http://FINAL_VM_IP:PORT/api
EXPO_PUBLIC_DOCKER_IMAGE_NAME=teknofest-2026/trafik-yz:final
EXPO_PUBLIC_DOCKER_IMAGE_SHA256=<64-karakter-sha256>
```

Ardından yeniden `npm run android:release` çalıştırın. `EXPO_PUBLIC_API_BASE`, final Android cihazından erişilebilen mutlak `http://` veya `https://` adresi olmalıdır.

## Android final zinciri

- Uygulama arayüzü APK içine paketlenir; bilgisayar veya ayrı frontend sunucusu gerekmez.
- QoD başarılıysa master HLS içindeki **tam 1080p**, başarısızsa **tam 240p** varyant seçilir. İstenen çözünürlük master listede yoksa başka kalite sessizce kullanılmaz; kayıt açık hata ile durur.
- Android Media3 Transformer tüm yayını uygulama-private storage içinde `video.mp4` olarak dışa aktarır.
- Kayıt Android foreground service + wake lock ile, büyük dosya yüklemesi ise foreground data-sync service ile uygulama arka plana alınsa da etkin tutulur.
- Seçilen varyantın bant genişliğine göre gerekli disk alanı önceden hesaplanır; en az 256 MiB çalışma alanı olmadan kayıt başlamaz.
- MP4 boyutu, süresi, gerçek çözünürlüğü, segment sayısı, SHA-256 değeri ve 300 saniye sınırı doğrulanır.
- MP4 yeniden kodlanmadan `ZipEntry.STORED` ile `video.zip` içine alınır.
- ZIP oluşturulmadan önce MP4 SHA-256 yeniden hesaplanır; ZIP tekrar açılıp içindeki tek MP4'ün SHA-256 değeri ikinci kez karşılaştırılır.
- Lifebox kuruluysa doğrudan hedeflenir; değilse Android paylaşım menüsü açılır.
- MP4, belleğe tamamen alınmadan multipart olarak backend'e gönderilir; cookie, korelasyon kimlikleri ve `Idempotency-Key` korunur.
- Backend'in `202 Accepted` yanıtındaki `jobId` sorgulanır; tamamlanan `results.json` şema kontrolünden sonra uygulamada gösterilir.
- Canlı QoD yalnız backend `providerHttpStatus: 201`, `qosStatus: REQUESTED`, `qosProfile: teknofest2026`, geçerli `duration` ve `sessionId` döndürürse başarılı sayılır. Sıfırlamada aktif QoD oturumu `DELETE /api/qod/sessions/:id` ile kapatılır.
- Akış sıfırlanırken aktif native iş iptal edilir ve yalnız ilgili `final_runs/<recordingJobId>` klasöründeki eski MP4/ZIP silinir; üç prova cihaz depolamasında birikmez.

## Kontroller

```bash
npm run check
npx expo prebuild --platform android --clean
npx expo export --platform android
```

Testler NV geçiş kapısını, sıkı QoD `201/REQUESTED` doğrulamasını, geçersiz QoD oturumu temizliğini, QoD başarısız→240p yolunu, tam 240p/1080p seçimini, MP4/ZIP/yükleme sözleşmesini, üç ardışık final provasını, native kaynak sözleşmesini, geçiş animasyonunu ve yakınlaştırma engelini kapsar.

## Önemli dosyalar

- `src/screens/AppScreen.tsx`: WebView, native komut köprüsü ve Open Gateway dönüşü
- `modules/trafik-yz-final/`: Android Media3, ZIP, Lifebox, HTTP ve upload uygulaması
- `web/js/final/`: final durum makinesi ve sonuç şeması
- `web/runtime-config.js`: tarayıcı varsayılanları; Android build ayarları bunun üzerine güvenli biçimde yazılır
- `docs/API_CONTRACT.md`: mobil–backend sözleşmesi
- `docs/FINAL_CANLI_DEMO_PROVASI.md`: yedi maddelik cihaz prova planı
- `docs/BACKEND_HARIC_MOBIL_TAMAMLAMA.md`: backend beklenirken iki APK ve fiziksel mobil kabul adımları
- `docs/ANDROID_FINAL_HANDOFF.md`: native uygulama ayrıntıları ve kalan cihaz doğrulamaları
