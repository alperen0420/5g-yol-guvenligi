# Samsung Galaxy S25 · SIM ve canlı API kurulumu

Bu sürüm Galaxy S25 (`SM-S931*`), Android 15/16 edge-to-edge ekran düzeni ve telefondaki varsayılan mobil veri SIM'i için hazırlanmıştır. Canlı modda Number Verification, QoD, HLS kaydı ve video yükleme aynı hücresel ağ oturumunda tutulur. Wi-Fi açıksa Number Verification başlamadan işlem bloklanır; mobil ağ kurulamazsa açık hata verir.

## 1. Telefon ayarı

1. API'lerde kullanılacak SIM'i telefona takın.
2. **Ayarlar → Bağlantılar → SIM yöneticisi → Mobil veri** bölümünde bu SIM'i varsayılan seçin.
3. Mobil veriyi açın; uçak modunu, Wi-Fi'yi ve VPN'i kapatın.
4. Özel DNS kullanılıyorsa prova sırasında **Otomatik** konumuna alın.
5. En az 1 GB boş alan ve yeterli mobil veri kotası bırakın.

Uygulama telefon numarasını Android'den okumaz ve `READ_PHONE_NUMBERS`/`READ_PHONE_STATE` istemez. Kullanıcı formundaki numara ile Open Gateway'in hücresel hat doğrulaması karşılaştırılır. Çift SIM varsa Android'in **varsayılan mobil veri SIM'i** kullanılır.

## 2. Canlı APK ayarı

Build ortamında aşağıdaki değerler bulunmalıdır:

```text
EXPO_PUBLIC_TRAFIK_YZ_MODE=live
EXPO_PUBLIC_REQUIRE_CELLULAR=true
EXPO_PUBLIC_BLOCK_WIFI_DURING_NV=true
EXPO_PUBLIC_API_BASE=https://FINAL_BACKEND_ADRESI/api/v1
EXPO_PUBLIC_AUTH_START_URL=https://FINAL_BACKEND_ADRESI/api/auth/number-verification
EXPO_PUBLIC_NV_PROMPT_NONE=false
EXPO_PUBLIC_QOD_DURATION_SECONDS=300
EXPO_PUBLIC_RECORDING_DURATION_SECONDS=113.92
EXPO_PUBLIC_DOCKER_IMAGE_NAME=teknofest-2026/trafik-yz:final
EXPO_PUBLIC_DOCKER_IMAGE_SHA256=<64-karakter-sha256>
```

`EXPO_PUBLIC_API_BASE`, Galaxy S25'in mobil internetinden erişilebilen mutlak adres olmalıdır. `localhost` telefondaki uygulamayı, `192.168.*` ve `10.*` adresleri ise çoğu hücresel ağda erişilemeyen özel ağı ifade eder. Özel APN/VPN yoksa public HTTPS kullanın.

Canlı build, API adresi eksik veya `localhost` ise başlamadan durur. Open Gateway istemci sırrını, erişim token'ını veya takım keystore parolasını `EXPO_PUBLIC_*` değişkenlerine koymayın; bunlar APK içinde görünür olur.

## 3. Derleme ve S25 ön kontrolü

```bash
npm ci
npm run android:release:signed
npm run android:s25:check
npm run android:s25:install -- dist/trafik-yz-final-signed-release.apk
```

S25 kontrolü şunları doğrular:

- Üretici/model: Samsung Galaxy S25 (`SM-S931*`)
- Android API 35 veya daha yeni
- Hazır SIM
- Mobil veri açık, uçak modu kapalı
- En az 512 MiB boş alan

Wi-Fi açıksa cihaz kontrolü uyarı verir ve canlı Number Verification varsayılan olarak başlamaz. Wi-Fi/VPN'i kapatıp mobil veri SIM'ini açık bırakın.

## 4. Veri kullanımı ve süre

1080p akış yaklaşık 9,16 Mbps ise 113,92 saniyelik kayıt teorik olarak yaklaşık 130 MB olabilir. Aynı MP4 backend'e yeniden yüklendiğinde toplam hücresel trafik 260 MB'a yaklaşabilir. Prova öncesinde SIM kotasını ve backend'in yeterli upload limitini doğrulayın. QoD, trafiğin ücretsiz olduğu anlamına gelmez.

## 5. Fiziksel kabul sırası

1. Uygulama açıldığında üst içerik kamera deliğinin, alt navigasyon da hareket çubuğunun altında kalmamalı.
2. Telefon numarası doğrulamasında hata olmadan hücresel ağ oturumu kurulmalı.
3. `devicePhoneNumberVerified: true` alınmadan QoD açılmamalı.
4. QoD `201 / REQUESTED` veya `AVAILABLE` ise tam 1920×1080 HLS hazırlanmalı.
5. QoD başarısızsa kayıt kilitli kalmalı; yalnız kullanıcı fallback'i onaylayınca tam 426×240 hazırlanmalı.
6. Oynatıcıda görülen varyant URL ile native kayda verilen URL aynı olmalı.
7. QoD `300` saniye; kayıt `113,92` saniye olmalı ve cihaz tamamlama süresi `300` saniyeyi aşmamalı.
8. Token süresi dolduğunda NV otomatik yenilenmeli, QoD yalnız bir kez tekrarlanmalı.
9. Kayıt sırasında Wi-Fi açıldığında canlı akış yine hücresel ağda kalmalı.
10. Mobil veri kesildiğinde başarı gösterilmemeli; bağlantı döndüğünde güvenli tekrar mümkün olmalı.
11. MP4 upload, AI sorgusu ve sonuç ekranı tamamlanmalı.
12. Akış sıfırlandığında hücresel ağ bağı ve QoD kaynağı bırakılmalı.

Kaynak/test doğrulaması fiziksel SIM, operatör kapsaması, gerçek backend ve Open Gateway hesabının yerini tutmaz; son maddeler gerçek Galaxy S25 üzerinde uygulanmalıdır.
