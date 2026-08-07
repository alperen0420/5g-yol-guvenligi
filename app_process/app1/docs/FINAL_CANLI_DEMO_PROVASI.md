# Final Canlı Demo · Cihaz Provası

Bu prova, `Final Yarışma Senaryosu (1).pdf` içindeki canlı demo puan kapılarını aynı sırada doğrular. Her koşudan önce uygulamadaki akışı sıfırlayın ve aynı APK/backend/image üçlüsünü kullanın.

## Prova öncesi sabitleme

- Final APK'yı doğrudan Android cihaza kurun.
- Wi-Fi'yi kapatın; Number Verification ve QoD sırasında gerçek Turkcell SIM/hücresel veri kullanın.
- `EXPO_PUBLIC_API_BASE` final VM'nin `/api/v1` adresini göstermeli.
- Docker imaj adı `teknofest-2026/` ile başlamalı.
- İbraz edilecek Docker SHA-256 ile backend'in çalıştırdığı imaj SHA-256 aynı olmalı.
- Lifebox kurulu ve hakemle paylaşım yapılacak hesap açık olmalı.

## Backend olmadan şimdi tamamlanacak mobil prova

Bu bölüm backend/model hazır olmadan Android tarafını bitirmek içindir. Number Verification ve QoD burada simüledir; HLS→MP4, çözünürlük seçimi, süre sınırı, SHA-256, ZIP ve Lifebox paylaşımı gerçektir.

1. Normal ve QoD fallback prototip APK'larını üretin:

   ```bash
   npm run android:release:prototype
   npm run android:release:qod-fallback
   ```

2. Cihaz bağlantısını doğrulayıp normal prototipi kurun:

   ```bash
   npm run android:device:check
   node scripts/device-rehearsal.mjs dist/trafik-yz-prototype-release.apk
   ```

3. Yanlış numarayla NV'nin QoD/kayıt adımlarını kilitlediğini, ardından test numarasıyla kapının açıldığını doğrulayın.
4. Normal prototipte QoD'yi başlatın. Kaydı tamamlayın ve İzler'de seçilen çözünürlük yüksekliğinin `1080`, sürenin hedefin en az `%95`'i, sonucun 300 saniyenin altında ve SHA-256'nın 64 karakter olduğunu doğrulayın.
5. Kayıt sürerken uygulamayı yaklaşık 10 saniye arka plana alıp geri dönün. Android kayıt bildirimi görünmeli ve işlem kaldığı yerden sürmelidir. Uygulamayı zorla durdurmayın; zorla durdurma bilinçli olarak `RECORDING_INTERRUPTED` sayılır.
6. `video.zip` dosyasını Lifebox'a paylaşın, tekrar indirin, tek girdinin `video.mp4` olduğunu ve SHA-256 değerinin uygulamadaki değerle eşleştiğini doğrulayın.
7. Fallback APK'yı kurun:

   ```bash
   node scripts/device-rehearsal.mjs dist/trafik-yz-prototype-qod-fallback-release.apk
   ```

8. Aynı akışta QoD'nin bilinçli `503` ile başarısız olduğunu ve kaydın kilitli kaldığını doğrulayın. “QoD olmadan düşük kaliteyle devam et” seçeneğini onaylayınca oynatıcı ve native kaydın aynı tam 426×240 varyant URL'sini kullandığını doğrulayın.
9. Normal prototipi yeniden kurup tam mobil zinciri üç kez çalıştırın. Her koşuda yeni flow/kayıt kimliği, ayrı MP4/ZIP ve temiz durum oluşmalıdır; sıfırlama önceki app-private kayıt klasörünü otomatik silmelidir.
10. Bir hata koşusunda kayıt sırasında ağı kısa süre kapatın. İşlem başarı gibi görünmemeli; açık hata vermeli ve ağ döndüğünde yeni kayıt güvenle başlatılabilmelidir.

Bu prova geçtiğinde backend dışındaki mobil uygulama kodu kapanmış sayılır. Gerçek NV/QoD puanı için aşağıdaki canlı prova yine ekip backend'i, gerçek Turkcell SIM ve Open Gateway gerektirir.

## Tek tam koşu

1. **Number Verification**
   - Test/final MSISDN'i girin.
   - Beklenen: `COMPLETED` ve `devicePhoneNumberVerified: true`.
   - Bu adım başarısızsa diğer butonların açılmadığını doğrulayın.

2. **Quality-on-Demand**
   - QoD oturumunu başlatın.
   - Başarı koşulu: HTTP `201`, `qosStatus: REQUESTED` veya `AVAILABLE`, session ID ve 300 saniye.
   - Ayrı bir `401` provasında NV'nin otomatik yenilendiğini ve QoD'nin yalnız bir kez tekrarlandığını doğrulayın.
   - Timeout/500 sonucunda kayıt kilidinin korunduğunu; yalnız açık kullanıcı onayından sonra tam 426×240 seçildiğini doğrulayın.

3. **HLS kaydı ve MP4**
   - Kaydı başlatın ve kronometreyi aynı anda çalıştırın.
   - Başarı koşulu: oynatıcıyla aynı tam 1920×1080 varyanttan 113,92 saniyelik `video.mp4`; 300 saniyelik QoD penceresi; toplam işlem 300 saniyeden kısa; ses izi var ve A/V süre farkı en çok 0,5 saniye.
   - İzlerde seçilen kalite, segment sayısı, dosya boyutu ve SHA-256 bulunmalı.

4. **ZIP ve Lifebox**
   - `video.zip` oluşturup Lifebox ile paylaşın.
   - Lifebox'tan indirilen ZIP'i açın.
   - İçindeki MP4'ün SHA-256 değeri uygulamadaki MP4 SHA-256 ile aynı olmalı.

5. **Backend yükleme**
   - MP4'ü backend'e gönderin.
   - İlerleme kesintisiz görünmeli; backend `202 Accepted`, `uploadId` ve `jobId` dönmeli.
   - Backend dosya boyutu ve SHA-256 değerini doğrulamalı; aynı idempotency anahtarı ikinci AI işi başlatmamalı.

6. **Otomatik inference ve sonuç**
   - `202` sonrasında inference kullanıcıdan ek komut almadan başlamalı.
   - Durum `PROCESSING → DONE` ilerlemeli.
   - `results.json` uygulamadaki AI Sonucu ekranında açılmalı ve final şemasından geçmeli.

7. **Tekrarlanabilirlik**
   - Akışı sıfırlayıp aynı zinciri üç kez tamamlayın.
   - Her koşuda yeni `flowId`, `correlationId`, `uploadId` ve `jobId` oluşmalı.
   - Önceki koşunun sonucu, ilerlemesi veya hata durumu yeni koşuya sızmamalı.

## Kaydedilecek kanıtlar

Her koşu için şu kısa tabloyu doldurun:

| Alan | Değer |
|---|---|
| APK SHA-256 | |
| Docker image SHA-256 | |
| NV sonucu | |
| QoD sonucu / session ID | |
| Seçilen kalite | |
| MP4 süre / boyut / SHA-256 | |
| Kayıt toplam süresi | |
| Lifebox round-trip SHA eşit mi? | |
| Upload ID / AI job ID | |
| Inference süresi / sonuç | |

## Zorunlu iki hata provası

- **NV başarısız:** QoD, kayıt ve upload kapalı kalmalı; canlı demo zinciri devam etmemeli.
- **QoD başarısız:** Kayıt kendiliğinden açılmamalı; yalnız kullanıcının açık düşük-kalite onayından sonra tam 426×240 ile devam etmeli.

Bu iki hata provası tamamlanmadan yalnız başarılı yolun çalışması final hazırlığı sayılmaz.
