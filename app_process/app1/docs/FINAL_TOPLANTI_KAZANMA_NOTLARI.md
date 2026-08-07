# Final Toplantısı · Dereceye Taşıyacak Kararlar

Bu belge 3 Ağustos 2026 tarihli 58:10'luk final toplantısının, resmî final senaryosu, UX kılavuzu, Open Gateway dokümanı ve operasyon rehberiyle çapraz kontrol edilmiş aksiyon özetidir. Genel toplantı konuşmaları ve lojistik ayrıntılar bilinçli olarak çıkarılmıştır.

> Not: Bu belge toplantı kaydını özetler. Güncel uygulama sözleşmesi `API_CONTRACT.md` dosyasıdır: mobil hem `REQUESTED` hem `AVAILABLE` durumunu kabul eder; QoD hatasında kayıt ancak açık kullanıcı onayıyla 426×240 olarak açılır.

## 1. Puanı doğru yere yatırın

| Kulvar | Ağırlık | Kazanma odağı |
|---|---:|---|
| Düşük kaliteli video AI | %25 | Gerçek kamera gürültüsü ve küçük detaylarda dayanıklılık |
| Yüksek kaliteli video AI | %25 | 10 dakika altında, bellek/CPU verimli ve deterministik inference |
| Canlı demo | %25 | NV → QoD → cihazda HLS kaydı → MP4/ZIP → backend → AI → mobil sonuç |
| Sunum | %25 | Mühendislik kararını, araştırmayı ve güvenilirliği 10 dakikada kanıtlama |

Toplantıda özellikle, finalin yalnızca model doğruluğunu değil daha önce ölçülmeyen ağ API'si, mobil, backend, sistem entegrasyonu, gecikme yönetimi ve arayüz kalitesini ölçtüğü vurgulandı (`10:35–13:01`).

## 2. Diskalifiye veya büyük puan kaybı doğurabilecek kırmızı çizgiler

1. **NV başarısızsa canlı demo 0 puan.** Doğrulama kapısı bypass edilemez.
2. **Final cihazı organizasyonun verdiği Android cihazdır.** Uygulama APK olarak yüklenir (`24:37–25:03`).
3. **HLS kaydı mobil cihazda yapılır.** Backend'in yayını indirip MP4 üretmesi şartı karşılamaz (`22:38–22:59`, `37:07–38:32`).
4. **Beş dakika video uzunluğu değildir.** 300 saniyelik QoD penceresinden alınan 113,92 saniyelik yarışma yayınını mobilde MP4'e dönüştürmenin üst sınırıdır (`52:48–52:54`).
5. **QoD hatası akışı kendiliğinden ilerletmez.** Kayıt kilitli kalır; kullanıcı açıkça kabul ederse tam 426×240 güvenli varyantla devam edilir.
6. **Canlı inference elle Web UI'dan başlatılmaz.** Mobil yükleme sonrası backend aynı final imajını otomatik tetikler (`34:54–35:45`).
7. **Canlı demo ve hakem değerlendirmesi aynı Docker imajını kullanır.** 7 Ağustos 21.00'dan sonra değiştirilmez; SHA-256 alınır (`45:04–47:05`).
8. **Aynı video + aynı imaj farklı sonuç üretmemeli.** Canlı sonuç ile Lifebox videosundan alınan sonucun açıklanamaz biçimde farklı olması diskalifiye riski taşır (`46:16–47:05`).
9. **VM'de yalnızca tek nihai imaj bırakılır.** İmaj adı `teknofest-2026/` ile başlamalıdır.

## 3. Mobil ekip

### Zorunlu akış

```text
Number Verification
→ QoD 201/REQUESTED veya AVAILABLE; hata halinde açık onaylı 426×240 fallback
→ master M3U8 üzerinden gerçek ABR streaming
→ cihazda segment kaydı
→ cihazda video.mp4
→ SHA-256
→ video.zip ve Lifebox paylaşımı
→ gerçek video.mp4 backend yüklemesi
→ PROCESSING / DONE / FAILED
→ results.json görünümü
```

### Uygulama kararları

- Master M3U8 içindeki 1080p ve 240p varyantları gerçek HLS istemcisiyle işleyin. “Butona basıp tüm dosyayı indirme” streaming sayılmıyor (`37:20–38:26`).
- QoD başarılıysa tam 1920×1080 seçin. Başarısızlıkta kayıt kilidini koruyun; yalnız açık kullanıcı onayından sonra tam 426×240 seçin.
- Segment sırası, toplam süre, dosya boyutu, SHA-256 ve tamamlama süresini cihazda kaydedin.
- MP4'ü ham video olarak Lifebox'a vermeyin. Lifebox galeri medyasını yeniden sıkıştırabilir; MP4'ü **ZIP içinde** paylaşın (`27:15–28:24`).
- Lifebox hesabını yarışmadan önce takım adına açın; organizasyon hesap sağlamıyor (`38:41–39:10`).
- Ana ekranda teknik ID yığını göstermeyin. Jüriye o anki görev, süre, kalite, ilerleme ve sonuç gösterilsin; Flow/Correlation ayrıntıları “İzler” ekranında kalsın.
- Aynı zaman damgasındaki farklı bulguları koruyun; `zaman_saniye` tek başına satır kimliği değildir.

### Mobil kabul testleri

- NV başarısız → hiçbir sonraki adım açılamıyor.
- QoD timeout/500 → kayıt kilitli; açık onaydan sonra tam 426×240 açılıyor.
- 1080p ve 240p ABR değişimi → kayıt bozulmuyor.
- Kayıt + MP4 toplamı `< 300 sn`.
- Ekran kapanması, uygulama arka planı ve kısa ağ kopması kontrollü hata üretiyor.
- ZIP'ten çıkarılan MP4'ün SHA-256 değeri cihazdaki MP4 ile aynı.
- 130–200 MB MP4 yüklemesinde ilerleme ve idempotent yeniden deneme çalışıyor.

## 4. Backend ve Open Gateway ekibi

- Backend aynı VM'de mobil ile Open Gateway/AI arasında gateway görevi görmeli (`42:47–43:36`). Ayrı servis gerekiyorsa gerekçesi sunulmalı; zorunlu değil.
- `client_secret`, authorization code ve token'lar yalnızca backend'de tutulmalı.
- Authorization Code akışında `state` doğrulaması yapılmalı; callback URL sabit olmalı.
- Exact scope'lar:

  ```text
  openid
  dpv:FraudPreventionAndDetection#number-verification:verify
  dpv:RequestedServiceProvision#quality-on-demand:sessions:create
  ```

- QoD gövdesi `qosProfile: teknofest2026`, `applicationServer.ipv4Address: 0.0.0.0/0` olmalı.
- Open Gateway `201 Created + REQUESTED` döndüğünde beklemeden başarılı sayın; sağlayıcı doğrudan `AVAILABLE` döndürürse mobil bunu da kabul eder (`33:15–33:48`).
- Mobilin gerçek MP4 ikili verisini kabul edin. Yalnızca `recordingId` alan bir JSON endpoint final mimarisine uygun değil.
- Büyük yükleme için 15 saniyelik genel HTTP timeout kullanmayın. En az 200 MB ile reverse proxy body-size, disk, socket timeout ve yarım yükleme temizliğini test edin.
- Yüklemeyi geçici dosyaya stream edin, SHA-256 doğrulayın, sonra atomik biçimde `/app/data/input/video.mp4` yoluna taşıyın.
- `202 Accepted` ile `uploadId + jobId` dönün; aynı idempotency anahtarı ikinci AI işi oluşturmamalı.
- Sonuç `/app/data/output/results.json` yolundan alınmalı; mobilde `PROCESSING / DONE / FAILED` sözleşmesi korunmalı.
- Flow ID, Correlation ID, Request ID, QoD Session ID, Upload ID ve Job ID aynı log zincirinde aranabilir olmalı.

## 5. AI ekibi

### En yüksek getirili çalışma

Toplantıdaki en güçlü öneri: Faz 2 videosunu ekip olarak baştan, bir hakem gibi işaretleyin; sonra kendi etiketlerinizi verilen ground truth ile karşılaştırın (`40:00–40:29`). Farkları “model hatası” ve “etiket yorum farkı” diye ayırıp fine-tune edin.

### Skor mantığı

- Ground truth zamanı tam puandır.
- Gecikme arttıkça puan lineer azalır; yaklaşık +10 saniyede o bulgunun puanı sıfıra iner (`31:09–31:58`).
- Doğru ve gerçekten görünür bir erken tespit, look-ahead penceresinde bonus alabilir; örnekte 5 puanlık bulgu 5,5 puana çıkabiliyor (`31:58–32:36`).
- Bir olay/nesne/yolcu **ilk görünür olduğu anda** ve her instance için bir kez raporlanır.
- Aynı araç yaşam döngüsünde aynı etiketi tekrar basmak false positive'dir (`33:58–34:23`, `47:13–50:16`).
- Yeni araç yeni instance'tır; aynı etiket yeniden verilebilir.
- Yolcu sayısı, bütün koltuk alanı yeterince görünür ve kişi sayısı net olduğunda yazılmalı (`30:00–30:40`).

### Görsel riskler

- Karanlıktan çok güneşli ortam, parlama ve cam yansımasına hazırlanın (`51:20–51:40`).
- Yansımayı ikinci nesne/telefon/insan sanan tekrar tespitleri instance takibiyle bastırın.
- Düşük kalite modeli küçük nesne ve eylem ayrıntısında test edin.
- Yüksek kalite modeli yalnız doğrulukla değil süre, GPU/CPU ve bellek tüketimiyle optimize edin (`12:06–13:01`).
- Pipeline deterministik olmalı: sabit seed, sabit preprocessing, aynı model ağırlığı, kararlı sıralama ve kontrollü eşik.

## 6. Sunum ve jüri demosu

- Sunum toplam en fazla 10 dakika. Birden fazla takım üyesi bölüşebilir; sunan kişinin kaptan olma zorunluluğu yok (`40:54–41:12`).
- Sunumu dört bölüme ayırın:

  1. `0:00–1:15` Problem, tek cümlelik değer önerisi ve mimari.
  2. `1:15–5:30` Kesintisiz canlı akış: NV → QoD → mobil kayıt → ZIP/Lifebox → upload → AI → sonuç.
  3. `5:30–8:15` AI: düşük/yüksek kalite, zamanlama skoru, dedupe, parlama/yanılsama önlemleri.
  4. `8:15–10:00` Güvenilirlik kanıtı: timeout/fallback, SHA-256, aynı imaj, test matrisi ve ölçümler.

- Toplantı, Hi-Fi tasarımın özellikle verilmediğini; yaratıcılık, estetik ve mühendislik sunumuyla ayrışmanızın beklendiğini açıkça söyledi (`14:37–15:29`). Arayüz bir “developer dashboard” gibi değil, bitmiş ürün gibi görünmeli.
- Jüri karşısında ham Flow ID okumayın. Ekran yalnızca karar vermeyi kolaylaştıran bilgiyi göstermeli; teknik kanıt gerektiğinde “İzler” açılmalı.
- Canlı demo için Web UI'dan manuel inference başlatmayın. Ancak hakemlerin sonraki AI değerlendirmesinde organizasyonun Web UI'ı kullanılacak; Docker imajı oradan sorunsuz `SUCCESS` vermeli.

## 7. Cuma gerçek cihaz provası

Toplantıda cihaz ve SIM/hat koşullarının cuma sabahı/öğlene kadar test edilebileceği söylendi (`55:40–56:07`). Bu zamanı tasarım rötuşuna değil aşağıdaki prova sırasına ayırın:

1. APK kurulum ve izinler.
2. Hücresel veri üzerinden NV callback.
3. QoD `201/REQUESTED` veya `AVAILABLE`; kasıtlı hata halinde açık onaylı fallback.
4. Gerçek HLS ABR kaydı, 5 dakika kronometresi ve MP4 doğrulaması.
5. `video.zip` paylaşımı ve Lifebox'tan geri indirip SHA-256 karşılaştırması.
6. 130 MB+ mobil upload, otomatik inference ve sonuç dönüşü.
7. Aynı video için canlı sonuç ile VM/Web UI sonucunu karşılaştırma.
8. Uçtan uca akışı üç kez arka arkaya, state temizliğiyle tekrar çalıştırma.

## 8. Son teslim kontrolü

- [ ] APK organizasyon cihazında açılıyor.
- [ ] NV bypass yok; gerçek hücresel akış çalışıyor.
- [ ] QoD `201/REQUESTED` veya `AVAILABLE` başarı; hata açık onaylı 426×240 fallback.
- [ ] HLS cihazda kaydediliyor ve 5 dakika altında MP4 oluyor.
- [ ] MP4 SHA-256 hesaplanıyor; `video.zip` Lifebox'a yükleniyor.
- [ ] Gerçek MP4 backend'e aktarılıyor; AI otomatik tetikleniyor.
- [ ] `results.json` mobilde ve VM Web UI'da aynı.
- [ ] Düşük ve yüksek kalite inference ayrı ayrı 10 dakika altında.
- [ ] Tek nihai `teknofest-2026/...` imajı ve SHA-256 hazır.
- [ ] Sunum 9:30–9:45 aralığında prova edildi; 10 dakikayı geçmiyor.
