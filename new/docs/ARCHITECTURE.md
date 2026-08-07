# Sistem Mimarisi

## Çalışma Akışı

```text
video.mp4
   |
   v
main.py
   |
   +--> delivery/model_layout.py ------> manifest doğrulama ve ağırlık yerleşimi
   +--> delivery/video_preprocessor.py -> 4K normalizasyonu / düşük çözünürlük iyileştirme
   |
   +--> runtime/offline_runner.py -----> araç algılama ve ana araç takibi
   |       |                              sürücü/kabin ROI analizi
   |       |                              plaka-OCR, araç tipi ve renk
   |       |                              yüz yönü, yorgunluk ve davranışlar
   |       |                              hareket/yörünge analizi
   |       v
   |     events.jsonl
   |
   +--> delivery/native_plate_selector.py -> düşük çözünürlükte doğal karelerden plaka uzlaşısı
   +--> delivery/passenger_selector.py -> ana araç izine göre yolcu olayları
   +--> delivery/seatbelt_selector.py --> ana araç izine göre kemer olayı
   |
   v
delivery/teknofest_results.py
   |
   v
results.json
```

## Modül Sorumlulukları

| Katman | Sorumluluk |
| --- | --- |
| `main.py` | Resmi tek-video çağrısını yürütür; giriş, çalışma alanı, model kökü ve sonuç yolunu sabit sözleşmeye bağlar. |
| `pipeline.delivery.model_layout` | Model manifestindeki dosyaları kaynak ve SHA-256 bilgisiyle doğrular, çalışma zamanı yollarına yerleştirir. |
| `pipeline.delivery.video_preprocessor` | 1080p üzerindeki girdileri normalize eder; kısa kenarı en fazla 480 piksel olan girdileri hafif Real-ESRGAN ile en fazla 1280x720 çözünürlüğe iyileştirir. |
| `pipeline.runtime.offline_runner` | Kare örnekleme, algılama, takip, zamansal karar ve ara olay kayıtlarının orkestrasyonunu yapar. |
| `pipeline.runtime.components` | YOLO, OCR, yüz, poz, sınıflandırıcı ve benzeri model adaptörlerini ortak veri yapılarıyla sunar. |
| `pipeline.runtime.tracker` | Araç izlerini oluşturur; ana aracın ilişkili analizlere taşınmasını sağlar. |
| `pipeline.runtime.motion_weaving` | Yanal salınım, yön değişimi ve süre koşullarını değerlendirerek slalom sinyali üretir. |
| `pipeline.runtime.plate_metric_speed` | Plaka görünümü ve geometri üzerinden hız zaman serisi üretir; yeterli ölçüm yoksa sonuç üretmez. |
| `pipeline.delivery.native_plate_selector` | Analiz videosu büyütülmüşse ana araç izlerini doğal çözünürlüğe ölçekler; sahne dengeli plaka/OCR gözlemlerinden zamansal uzlaşı üretir. Değişmeyen veya yüksek çözünürlüklü girdilerde çalışmaz. |
| `pipeline.delivery.seatbelt_selector` | Ana araç izinden sürücü bölgesini seçer ve kemer ihlali olayını üretir. |
| `pipeline.delivery.passenger_selector` | Ana araç izine göre kabul edilen yolcu adaylarını resmi konum etiketlerine dönüştürür. |
| `pipeline.delivery.teknofest_results` | Araç özetini ve tespitleri resmi JSON şemasına dönüştürür, geçerli değerleri doğrular. |

## Karar İlkeleri

- Ana araç bilgisi, takip sürekliliği, görsel baskınlık, detaylı analiz kapsamı ve plaka gözlemi birlikte değerlendirilerek seçilir.
- Sürücü ve kabin analizi, ana araca bağlı ROI'lerde yapılır. Böylece aynı karedeki ilgisiz araçların sonuçlara karışması azaltılır.
- Davranış ve nesne kararları tek kare yerine zamansal süreklilik ve güven eşiğiyle üretilir.
- Düşük çözünürlük iyileştirmesi dört karelik temporal gruplarla çalışır; kare sayısı ve resmi zaman ekseni korunur.
- Düşük çözünürlükte görünüşe dayalı analiz iyileştirilmiş karelerden, plaka karakterleri ise rekonstrüksiyon kaynaklı OCR değişimini önlemek amacıyla aynı zaman damgalarındaki doğal karelerden alınır. Sahne parçaları eşit örneklenir ve biçimsel olarak geçerli OCR gözlemleri zamansal çoğunlukla birleştirilir.
- Aynı ana araç farklı iz parçalarına bölündüğünde arka koltuk doluluğu, en az iki bağımsız güçlü arka-yolcu gözlemiyle kararlı hale getirilir. İlk güçlü gözlem koltuk referansını kurar; ikinci koltuk yalnız birden fazla parçada eşzamanlı kanıtla açılır.
- Hız ölçümü yeterli görsel-geometrik kanıt gerektirir; bu koşul sağlanmadığında hız değeri dışa aktarılmaz.
- Resmi JSON'a yalnızca tanımlı araç bilgileri ve tespit etiketleri aktarılır.
