# Backend Hariç Mobil Tamamlama Planı

Bu belge yalnız Android mobil uygulama kapsamındadır. Mevcut tasarım, HTML/CSS, navigasyon ve geçiş animasyonu değiştirilmez. Number Verification, gerçek QoD, upload ve AI için ekip backend'i daha sonra bağlanacaktır.

## Kod tarafında tamamlananlar

- Release APK kendi arayüzünü paket içinden açar; ayrı bilgisayar/frontend sunucusu gerekmez.
- QoD başarısı canlı modda yalnız `providerHttpStatus: 201` + `qosStatus: REQUESTED/AVAILABLE` + `qosProfile: teknofest2026` + 60 saniye/session ID ile kabul edilir.
- QoD `401` döndürürse Number Verification otomatik yenilenir ve QoD yalnız bir kez tekrarlanır.
- QoD başarısızlığı kaydı kilitli tutar; kullanıcı açıkça onayladığında tam 426×240 yolu açılır.
- Master HLS'ten tam 1920×1080 veya tam 426×240 seçilir; başka çözünürlüğe sessiz geçiş yapılmaz. Oynatıcı ve kayıt aynı çözümlenmiş varyant URL'sini kullanır.
- Üretilen MP4'ün gerçek çözünürlüğü, süresi, boyutu, segment sayısı, SHA-256 değeri ve 300 saniye sınırı doğrulanır.
- Boş alan kayıttan önce hesaplanır; yetersiz cihazda iş başlamaz.
- Kayıt ve büyük dosya upload'ı foreground data-sync service ile arka planda etkin tutulur.
- MP4 SHA-256 değeri ZIP öncesinde tekrar hesaplanır; `STORED` ZIP yeniden açılıp içindeki tek MP4 ikinci kez doğrulanır.
- Sıfırlamada aktif kayıt iptal edilir, yalnız ilgili app-private MP4/ZIP klasörü silinir ve aktif QoD oturumu backend logout'tan önce kapatılır.
- Takım keystore'u geldiğinde imzalı release build'i kaynak değiştirmeden üretilebilir.

## 1. Bilgisayarı hazırlama

Gerekli araçlar:

- Node.js `20.19.4+`
- Java 17
- Android Studio ve Android SDK Platform-Tools
- USB hata ayıklaması açık Android 7.0+ telefon

Proje kökünde:

```bash
npm ci
npm run check
npm run android:device:check
```

Son komut tek yetkili ADB cihazını, API seviyesini ve boş alanı denetler. Birden fazla cihaz varsa hedef seri numarasını `ANDROID_SERIAL` ortam değişkeniyle seçin.

## 2. Backend olmadan iki APK üretme

Normal QoD-success prototipi; gerçek native kayıt tam 1920×1080 hedefler:

```bash
npm run android:release:prototype
```

Çıktı:

```text
dist/trafik-yz-prototype-release.apk
```

QoD-failure prototipi; QoD hatasını simüle eder, açık kullanıcı onayından sonra gerçek native kayıt tam 426×240 hedefler:

```bash
npm run android:release:qod-fallback
```

Çıktı:

```text
dist/trafik-yz-prototype-qod-fallback-release.apk
```

Yerel Android SDK yoksa GitHub Actions içindeki **Android Prototype APK** işini manuel çalıştırın. `qod_scenario: success` normal APK'yı, `qod_scenario: failure` fallback APK'sını üretir. Artefaktta APK ile `SHA256SUMS.txt` birlikte bulunur.

## 3. Telefona kurma

Normal prototip APK:

```bash
node scripts/device-rehearsal.mjs dist/trafik-yz-prototype-release.apk
```

Fallback APK:

```bash
node scripts/device-rehearsal.mjs dist/trafik-yz-prototype-qod-fallback-release.apk
```

Komut APK SHA-256 değerini yazdırır, `adb install -r` ile kurar, paket kimliğini denetler ve uygulamayı açar. Telefonda farklı anahtarla imzalanmış eski sürüm varsa script veri silmeden durur; kaldırma kararını kullanıcıya bırakır.

## 4. Mobil kabul provası

| Sıra | İşlem | Geçme koşulu |
|---:|---|---|
| 1 | Telefonu uçak moduna alıp uygulamayı aç | Paket içi arayüz açılır; bilgisayar gerekmez |
| 2 | Yanlış numara gir | QoD, kayıt ve upload kilitli kalır |
| 3 | Ağı yeniden aç; normal prototipte test numarası + QoD + kayıt | MP4 tam `1920×1080`, oynatıcı/kayıt URL'si aynı, süre `60 sn` ve toplam `<300 sn` |
| 4 | Kayıt sırasında 10 sn arka plana geç | Foreground bildirimi görünür; dönüşte kayıt sürer/tamamlanır |
| 5 | ZIP oluştur ve Lifebox'a paylaş | ZIP tek `video.mp4` içerir; indirilen MP4 SHA-256 eşleşir |
| 6 | Fallback APK'da aynı akışı çalıştır | QoD `503` ile başarısız ve kayıt kilitli; açık onaydan sonra MP4 tam `426×240` olur |
| 7 | Kayıt sırasında ağı kısa süre kes | İş başarı gibi görünmez; açık hata verir ve yeni deneme yapılabilir |
| 8 | Normal zinciri üç kez tekrarla | Her koşuda yeni kimlikler; sıfırlamada eski native klasör ve QoD oturumu temizlenir |

## 5. Takım imzalı APK

Keystore ve parolaları repoya koymadan güvenli terminal/CI ortamında tanımlayın:

```text
TRAFIK_YZ_RELEASE_STORE_FILE=<keystore yolu>
TRAFIK_YZ_RELEASE_STORE_PASSWORD=<store parolası>
TRAFIK_YZ_RELEASE_KEY_ALIAS=<alias>
TRAFIK_YZ_RELEASE_KEY_PASSWORD=<key parolası>
```

Ardından:

```bash
npm run android:release:signed
```

Komut dört değerden biri eksikse veya keystore bulunamazsa build başlamadan durur; debug anahtarına sessizce düşmez.

## 6. Backend ekibine verilecek iki zorunlu değişiklik

Number Verification sonrası backend kısa ömürlü mobil access token döndürmeli; uygulama bunu `/api/v1/...` çağrılarında `Authorization: Bearer ...` olarak kullanır. `POST /api/v1/qod/sessions` mobil yanıtı şu alanları birlikte döndürmelidir:

```json
{
  "sessionId": "...",
  "qosStatus": "REQUESTED",
  "providerHttpStatus": 201,
  "duration": 60,
  "qosProfile": "teknofest2026"
}
```

`qosStatus` alanı `REQUESTED` veya `AVAILABLE` olabilir. Ayrıca idempotent `DELETE /api/v1/qod/sessions/:sessionId` endpoint'i bulunmalıdır. Mobil sıfırlama bu çağrıyı logout'tan önce yapar.

## Tamamlandı sayma sınırı

Kaynak kodu ve otomatik kontroller mobil implementasyonu doğrular; gerçek HLS'nin final telefonda iki çözünürlükte tamamlanması, Lifebox round-trip'i ve üç fiziksel koşu yapılmadan “cihazda kanıtlandı” denmez. Bu son prova yeni geliştirme değil, final kabul testidir.
