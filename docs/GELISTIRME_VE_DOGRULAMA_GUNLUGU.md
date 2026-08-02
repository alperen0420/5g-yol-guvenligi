# Geliştirme ve Doğrulama Günlüğü

Bu belge, projenin 17 Temmuz 2026 tarihli teknik yayınından 2 Ağustos 2026
tarihli final uygulaması güncellemesine kadar kaynak kodda yapılan geliştirmeleri,
eklenen model bileşenlerini ve doğrulama sonuçlarını bir arada açıklar. Model
ağırlıkları kaynak kod deposunda tutulmaz; Hugging Face üzerindeki
`5g-guvenlik/5g-yol-guvenligi` deposundan `weights_manifest.json` aracılığıyla
indirilir ve çalıştırma öncesinde SHA-256 ile doğrulanır.

## 1. Güncel Sistem Özeti

Sistem, final senaryosunu uçtan uca karşılayan üç ana katmandan oluşur:

1. Flutter tabanlı **Trafik YZ** mobil uygulaması Number Verification, Quality on
   Demand (QoD), HLS kaydı, MP4 yükleme ve sonuç görüntüleme adımlarını yönetir.
2. FastAPI backend'i Open Gateway oturumunu yönetir, videoyu kabul eder, GPU
   çıkarım işini kuyruğa alır ve çalışma durumu ile sonuç dosyasını sunar.
3. Docker içindeki yapay zekâ hattı tek videoyu analiz ederek resmi
   `/app/data/output/results.json` dosyasını üretir.

Resmi çıktı; araç tipi, plaka, renk, sürücü eylemleri, kabin nesneleri ve yolcu
konumlarını kapsar. Ara modellerin ham çıktıları doğrudan dışa verilmez; ana araç
izi, ROI doğrulaması, zamansal süreklilik ve resmi etiket sözlüğü üzerinden
birleştirilir.

## 2. Değişiklik Geçmişi

| Tarih | Commit | Değişiklik | Doğrulanan sonuç |
| --- | --- | --- | --- |
| 17.07.2026 | `fa720f5` | Tek-video çıkarım hattı, Docker sözleşmesi, model manifesti, takip/hız/davranış modülleri, resmi JSON dışa aktarımı ve test altyapısı yayımlandı. | Kaynak kod, ağırlıklar ve çalışma çıktıları birbirinden ayrıldı; resmi giriş/çıkış yolları sabitlendi. |
| 17.07.2026 | `a60eca9` | Kullanılmayan uzak algılayıcı ve buna ait yapılandırma/bağımlılık kaldırıldı. | Üretim hattında çağrılmayan ağ tabanlı model yolu kalmadı. |
| 17.07.2026 | `d1777f7` | GitHub Actions sürümleri güncellendi. | CI, güncel action çalışma zamanlarına taşındı. |
| 02.08.2026 | `fae346a` | Final mobil uygulaması, FastAPI backend, Open Gateway istemcisi, HLS kaydı, video yükleme, çalışma sorgulama, Faz 2 değerlendiricisi ve araç özeti seçicisi eklendi. | Mobil istemciden resmi Docker çıkarımına uzanan final iş akışı kuruldu. |
| 02.08.2026 | `3815aaf` | Backend systemd servisine Docker grup erişimi eklendi. | VM servis kullanıcısının GPU Docker işini başlatabilmesi sağlandı. |
| 02.08.2026 | `fd86476` | Yüksek çözünürlüklü video ön işleme ve T4 çalışma optimizasyonu eklendi. | 4K giriş tek kez 1080p sınıfına normalize edilerek alt modellerin ortak analiz videosunu kullanması sağlandı. |
| 02.08.2026 | `b560616` | Kare örnekleme ve kemer seçimi T4 süre bütçesi içinde kaliteyi koruyacak biçimde düzenlendi. | Yaklaşık 114 saniyelik 4K doğrulama videosu T4 üzerinde 468 saniyede tamamlandı. |
| 02.08.2026 | `ebb59ff` | Yolcu konumları görüntü koordinatından araç koordinatına dönüştürüldü. | `arka_koltuk_1` ve `arka_koltuk_2` yönlerinin kamera açısından bağımsız tanımlanması sağlandı. |
| 02.08.2026 | `58a4a0d` | VM kurulum betiğine temiz Ubuntu üzerinde backend sanal ortamı oluşturma adımı eklendi. | Servis kurulumu Python ortamı önceden hazırlanmış olmasına bağımlı olmaktan çıkarıldı. |
| 02.08.2026 | `e203464` | Düşük çözünürlüklü final akışı için hafif Real-ESRGAN iyileştirmesi eklendi. | Kısa kenarı en fazla 480 piksel olan girişler, zaman ekseni korunarak en fazla 1280x720 çözünürlüğe iyileştirildi. |
| 02.08.2026 | `5edbd4b` | Düşük çözünürlükte yolcu aday seçimi ve zamansal koşullar düzenlendi. | Yolcu sinyalinin düşük çözünürlükteki iz parçalanmalarına dayanıklılığı artırıldı. |
| 02.08.2026 | `40b2fc0` | Düşük çözünürlük ön işlemesinde renk bilgisini koruyan RGB video yolu uygulandı. | Araç rengi ve görünüşe dayalı modellerin krominans kaybından etkilenmesi önlendi. |
| 02.08.2026 | `e0759ad` | Arka koltuk doluluğu, farklı bakış açıları ve iz parçaları arasında kararlı hale getirildi. | İkinci arka koltuk kararı için bağımsız ve zamansal olarak güçlü çoklu gözlem koşulu getirildi. |
| 02.08.2026 | `212e5be` | Düşük çözünürlükte plaka kimliği doğal çözünürlüklü karelerden yeniden seçilip zamansal uzlaşıyla okunmaya başlandı. | Yüksek ve düşük çözünürlük doğrulamalarında araç tipi, plaka ve renk GT ile eşleşti. |
| 02.08.2026 | `67b2524` | MediaPipe çalışma zamanı kontrollü kapatma desteği eklendi. | Tekrarlı çalıştırmalarda kaynak yaşam döngüsü temiz biçimde sonlandırıldı. |
| 02.08.2026 | `fe9c8c6` | Trafik YZ mobil arayüzü final akışına göre yenilendi; açık/koyu tema, adım kartları, sonuç filtreleri ve iz ekranı eklendi. | `flutter analyze` hatasız, üç Flutter testi başarılı ve release APK üretimi başarılıdır. |

Bu dönem toplamında başlangıç yayınına göre 92 dosyada değişiklik yapılmış;
10.244 satır eklenmiş ve 524 satır kaldırılmıştır.

## 3. Mimari Geliştirmeler

### 3.1 Ana araç ve ortak iz kullanımı

Araç algılama sonuçları ByteTrack ile zamansal izlere dönüştürülür. Ana araç;
görsel baskınlık, hareket sürekliliği, ayrıntılı analiz kapsamı ve plaka gözlemi
birlikte değerlendirilerek seçilir. Araç tipi, renk, plaka, sürücü ROI'si, kemer
ve yolcu seçicileri aynı ana araç izinden yararlanır. Bu yaklaşım, kadrajdaki park
halindeki veya arka plandaki araçların sürücü/kabin sonuçlarına karışmasını azaltır.

Araç kadrajdan çıktıktan sonra eski iz kutusu görüntü sınırına taşınarak
kullanılmaz. Geometri ve görünürlük koşullarını kaybeden ROI kapatılır; sistem
başka bir arka plan aracına otomatik olarak geçmez.

### 3.2 Çözünürlüğe göre çift video yolu

- 720p ve 1080p girişler yeniden kodlanmadan analiz edilir.
- 1080p üzerindeki girişler bir kez 1080p sınıfına normalize edilir.
- Kısa kenarı en fazla 480 piksel olan girişlerde hafif Real-ESRGAN uygulanır.
- Görünüşe dayalı modeller iyileştirilmiş kareleri kullanır.
- Plaka OCR, iyileştirmenin karakter üretme/değiştirme riskine karşı aynı zaman
  damgalarındaki doğal karelerde çalışır.
- Ana araç izleri analiz videosu ile doğal video arasında ölçeklenir; OCR
  gözlemleri videonun farklı bölümlerinden örneklenip zamansal çoğunlukla
  birleştirilir.

Bu ayrım, düşük çözünürlükte kabin ve yüz görünürlüğünü artırırken plaka metninin
doğal görüntüde korunmasını amaçlar.

### 3.3 Zamansal karar ve semantik doğrulama

Tek karelik model çıktıları doğrudan resmi olaya dönüştürülmez. İlgili bileşene
göre ardışık gözlem, minimum süre, güven, ROI ve iz kimliği koşulları uygulanır.
Telefon, sigara ve su içme adaylarında mevcut CLIP ağırlığı ikinci bir semantik
doğrulayıcı olarak kullanılır. CLIP tek başına olay üretmez; nesne/poz/davranış
adayının sınıfıyla aynı yönde kanıt sağladığında kararı destekler.

### 3.4 Slalom ve hareket analizi

`slalom` kararı, araç izinin normalize yanal konumu, yön değişimleri, salınım
genliği ve heading değişimi üzerinden üretilir. Tek bir yanal sapma veya hız
değeri yeterli değildir. Telefon ya da sigara olayının kısa süreli algılama
kesintisinin aynı hareketi ayrıca slalom olarak üretmemesi için iki saniyelik
zamansal bastırma uygulanır. Hız tahmini iç hareket analizi ve açıklanabilirlik
için korunur; resmi Faz 2 JSON şemasına ayrı bir hız alanı eklenmez.

### 3.5 Resmi sonuç üretimi

`src/pipeline/delivery/teknofest_results.py`, tüm ara olayları aşağıdaki resmi
yapıya dönüştürür:

```json
{
  "video_id": "video.mp4",
  "arac_bilgisi": {
    "tip": "suv",
    "plaka": "34ABC123",
    "renk": "siyah",
    "confidence_score": 0.89
  },
  "tespitler": [
    {
      "zaman_saniye": 4.2,
      "kategori": "sofor_eylemi",
      "etiket": "telefonla_konusma",
      "confidence_score": 0.91
    }
  ]
}
```

Şema dışı etiketler dışarı aktarılmaz; olaylar aynı etiket için zamansal olarak
birleştirilir ve güven değerleri `0.0-1.0` aralığında tutulur.

### 3.6 Çalışma zamanı ayarları

T4 süre bütçesi ile kısa süreli final olaylarını birlikte korumak için başlangıç
yayını sonrasında aşağıdaki yapılandırmalar değiştirilmiştir:

| Ayar | Önceki | Güncel | Amaç |
| --- | ---: | ---: | --- |
| Ana kare örnekleme aralığı | 3 kare | 4 kare | 600 saniyelik T4 bütçesini korumak |
| Sürücü eylemi çalışma aralığı | 3 kare | 2 kare | Kısa su içme/telefon olaylarında örnek kaybını azaltmak |
| Etrafa bakınma minimum süresi | 1,5 sn | 0,7 sn | Kısa fakat süreklilik gösteren baş hareketlerini korumak |
| Arkaya bakma minimum süresi | 1,0 sn | 0,7 sn | Kısa arkaya dönüş olayını yakalamak |
| Plaka-metrik kısa pencere | 0,6 sn | 0,8 sn | Kısa pencere gürültüsünü ve hız sıçramalarını azaltmak |
| Yanal hareket yumuşatma penceresi | 7 örnek | 5 örnek | Kısa ve hızlı yön değişimlerini aşırı bastırmamak |
| Nesne/davranış slalom bastırması | Yok | 2,0 sn | Aynı el hareketinin hem nesne eylemi hem slalom olarak çift etiketlenmesini azaltmak |
| Bilgisayar kararlılık koşulu | Genel nesne kuralı | En az 2 kararlı kare | Tek karelik kabin yansımalarını azaltmak |

Ayrıca kapalı sözlüklü COCO laptop sinyali, YOLO-World kabin çıktısıyla aynı
geometrik ve zamansal filtrelerden geçecek biçimde birleştirilmiştir. Ayarlar
video adına veya zaman damgasına bağlı değildir; model/iz gözleminin niteliğine
ve süresine göre uygulanır.

## 4. Model ve Karar Bileşenleri

| İşlev | Güncel bileşen | Kullanım biçimi | Resmi çıktıyla ilişkisi |
| --- | --- | --- | --- |
| Araç algılama | Ultralytics `yolov8s.pt` | Araç kutuları ve ByteTrack izleri | Ana araç seçimi ve tüm ROI'lerin referansı |
| Araç tipi | Jordo23 araç sınıflandırıcısı ve 8.951 sınıflı eşleme | Araç crop'undaki marka/model sınıfları resmi gövde tiplerine toplanır; iz boyunca skor birleştirilir | `arac_bilgisi.tip` |
| Araç rengi | YOLOv8n sınıflandırıcı | Ana araç crop'larında zamansal oy/puan birleştirmesi | `arac_bilgisi.renk` |
| Plaka tespiti | Morsetechlab YOLOv11s | Ana araç içindeki plaka kutusu | OCR ROI'si ve plaka-metrik hareket ölçümü |
| Plaka OCR | PaddleOCR PP-OCRv5 ONNX | Biçim filtresi, sahne dengeli örnekleme ve zamansal uzlaşı | `arac_bilgisi.plaka` |
| Yüz/sürücü çapası | InsightFace SCRFD ve YOLO-Face | Ana araç içinde sürücü yüzü ve kabin referansı | Sürücü eylemleri, kemer ve yolcu ROI'leri |
| Telefon | Ultralytics `yolo26m.pt` ve CLIP doğrulaması | Sürücü ROI'sinde nesne + semantik uyum | `telefonla_konusma` |
| Sigara | `cigarette_full_clean_gpu_best.pt` ve CLIP doğrulaması | Sürücü/yüz çevresinde nesne + semantik uyum | `sigara_icme` |
| Su içme | YOLO/poz adayı, MobileNetV3 ve CLIP | Şişe/el-yüz ilişkisi ile semantik doğrulama | `su_icme` |
| Arkaya bakma/etrafa bakınma | SixDRepNet | Yüz yaw açısı ve minimum süre | `arkaya_bakma`, `etrafa_bakinma` |
| Esneme/yorgunluk | MediaPipe Face Landmarker | Ağız açıklığı ve zamansal yüz işaretleri | `esneme` |
| Poz | `yolo11n-pose.pt` | El, yüz ve üst gövde ilişkileri | Davranış adaylarına yardımcı sinyal |
| Kabin nesneleri | YOLO-World, COCO YOLO ve CLIP | Ana araç kabin ROI'si, geometri ve kararlılık filtresi | `teknocan`, `bilgisayar` |
| Emniyet kemeri | Combined YOLOv8n-cls ve public40 seçici | Sürücü/yüz çevresi ve ana araç izi üzerinde zamansal karar | `emniyet_kemeri_ihlali` |
| Yolcu | Yüz adayları ve araç-koordinatlı zamansal seçici | Ana araç içindeki bağımsız yüz gözlemleri, sürücü reddi ve koltuk eşleme | `arka_koltuk_1`, `arka_koltuk_2`, `on_koltuk` |
| Slalom | Yanal iz, rapid-flip ve heading analizi | Normalize araç hareketi, çoklu yön değişimi ve süre koşulu | `slalom` |
| Hava durumu | YOLOv8n sınıflandırıcı | Sahne bağlamı | İç analiz bağlamı; resmi Faz 2 etiketi değildir |
| Düşük çözünürlük | Real-ESRGAN `realesr-general-x4v3.pth` | En fazla 1280x720 iyileştirme, kare/zaman ekseni koruma | Görünüşe dayalı modellerin giriş kalitesi |

### Bu dönemde eklenen model dosyaları

İlk teknik yayından sonra manifest envanterine iki model ailesi eklenmiştir:

1. **Jordo23 araç tipi sınıflandırıcısı:**
   `vehicle_classifier.pth` ve `class_mapping.csv`. Ham sınıf uzayı doğrudan
   raporlanmaz; resmi `sedan`, `suv`, `hatchback`, `pickup`, `minibus`,
   `panelvan`, `kamyon` sözlüğüne dönüştürülür.
2. **Real-ESRGAN düşük çözünürlük iyileştiricisi:**
   `realesr-general-x4v3.pth`. Yalnız düşük çözünürlük koşulunda etkinleşir.

Ayrıca daha önce manifestte bulunan CLIP `ViT-B-32.pt`, telefon, sigara ve su
içme adayları için yardımcı semantik doğrulayıcı olarak çalışma hattına
bağlanmıştır. Güncel manifestte toplam 22 dosya vardır ve tamamı yerel
doğrulamada beklenen boyut/SHA-256 değerleriyle eşleşmiştir.

## 5. Final Backend ve Mobil Uygulama

### 5.1 Backend

FastAPI servisi aşağıdaki işlevleri sunar:

- Open Gateway Authorization Code başlangıcı ve callback işlemleri
- Mobil deep-link oturum değişimi ve Number Verification sonucu
- QoD oturumu oluşturma
- HLS akış bilgisini sunma
- MP4 yüklemesini `202 Accepted` ile kabul edip GPU işini kuyruğa alma
- Son çalışma, çalışma durumu, resmi sonuç ve iz/audit bilgisi sorgulama

Her inference işi ayrı çalışma dizininde tutulur. Aynı GPU üzerinde bir iş
çalışırken diğerleri kuyrukta bekler ve varsayılan çıkarım süre sınırı 600
saniyedir. Open Gateway istemci sırrı ve erişim belirteçleri yalnız VM ortam
dosyasından okunur; kaynak koda veya mobil uygulamaya yazılmaz.

### 5.2 Trafik YZ Android uygulaması

Final uygulaması üç ana sekme içerir:

- **Akış:** Numara doğrulama, QoD, HLS kaydı, Lifebox paylaşımı, yükleme ve AI
  çalıştırma adımları.
- **AI Sonucu:** Resmi araç bilgisi ve kategori bazlı tespitler; eşzamanlı
  olaylar kaybedilmeden görüntülenir.
- **İzler:** Backend, gateway, QoD, akış ve inference hazırlık/çalışma durumu.

Uygulama başlangıcında gerçek oturum durumu backend'den alınır. Android deep-link
dönüşü, iç içe yönlendirme ve soğuk başlangıç durumları için koruma eklenmiştir.
Backend adresi release derlemesine `--dart-define=FINAL_BACKEND_URL=...` ile
verilir; kaynak kodda sabitlenmez.

Güncel release APK:

| Özellik | Değer |
| --- | --- |
| Dosya | `apps/final_mobile/build/app/outputs/flutter-apk/app-release.apk` |
| Boyut | 129.341.005 byte (123,3 MiB) |
| SHA-256 | `B24D5FE2102FC5843CF47028CDCDB4FC6FFA0F0F6128C74F2B63FB46E73DEDFA` |

Derleme ürünü Git deposuna eklenmez; aynı kaynak kod ve final backend adresiyle
yeniden üretilebilir.

## 6. Faz 2 Çalıştırma Sonuçları

Değerlendirme, aynı yaklaşık 114 saniyelik referans içeriğin yüksek çözünürlüklü
ve 240p sürümlerinde, olaylar için ±2 saniye eşleştirme toleransıyla yapılmıştır.
Bu ölçümler tek bir final referans videosuna aittir; veri dağılımının tamamına ait
genel doğruluk iddiası olarak yorumlanmamalıdır.

### 6.1 Toplam olay metrikleri

| Girdi | TP | FP | FN | Precision | Recall | F1 | Ortalama mutlak zaman hatası |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Yüksek çözünürlük | 23 | 12 | 11 | 0,6571 | 0,6765 | 0,6667 | 0,4239 sn |
| 240p | 16 | 19 | 18 | 0,4571 | 0,4706 | 0,4638 | 0,6050 sn |

### 6.2 Araç bilgisi

| Girdi | Araç tipi | Plaka | Renk |
| --- | --- | --- | --- |
| Yüksek çözünürlük | GT ile eşleşti (`suv`) | GT ile eşleşti | GT ile eşleşti (`siyah`) |
| 240p | GT ile eşleşti (`suv`) | GT ile eşleşti | GT ile eşleşti (`siyah`) |

240p plaka sonucunun korunması, `212e5be` ile eklenen doğal çözünürlük OCR
seçicisinin doğrudan sonucudur. İyileştirilmiş kareler araç/yüz/kabin analizi
için kullanılmaya devam ederken plaka karakterleri doğal videodan okunmuştur.

### 6.3 Etiket bazında F1 sonuçları

| Resmi etiket | Yüksek çözünürlük F1 | 240p F1 |
| --- | ---: | ---: |
| `bilgisayar` | 0,6667 | 0,0000 |
| `teknocan` | 0,2500 | 0,2857 |
| `arkaya_bakma` | 1,0000 | 0,0000 |
| `emniyet_kemeri_ihlali` | 0,2857 | 0,3636 |
| `esneme` | 1,0000 | 0,0000 |
| `etrafa_bakinma` | 0,5000 | 0,0000 |
| `sigara_icme` | 0,0000 | 0,0000 |
| `slalom` | 1,0000 | 0,6667 |
| `su_icme` | 0,5000 | 0,0000 |
| `telefonla_konusma` | 1,0000 | 0,0000 |
| `arka_koltuk_1` | 0,0000 | 0,0000 |
| `arka_koltuk_2` | 0,9600 | 0,9600 |
| `on_koltuk` | 1,0000 | 0,0000 |

Etiket bazındaki tablo, çözünürlük düşüşünün özellikle küçük sürücü nesneleri,
yüz eylemleri ve koltuk kimliği üzerindeki etkisini gösterir. Arka koltuk 2
seçicisi iki çözünürlükte de 12 doğru olay, bir fazla tespit ve sıfır kaçırma ile
F1=0,96 üretmiştir. Bu kararlılık; tek kare veya sabit koordinat yerine ana araç
izi, araç koordinatı ve bağımsız zamansal gözlem kullanılmasından elde edilmiştir.

### 6.4 T4 çalışma süresi

| Girdi | Süre | 600 saniye sınırı |
| --- | ---: | --- |
| 3840x2160, yaklaşık 114 sn | 468 sn | Geçti |
| 240p, yaklaşık 114 sn | 326 sn | Geçti |

Her iki çalışma da resmi konteyner giriş/çıkış sözleşmesiyle NVIDIA Tesla T4
üzerinde tamamlanmış ve üretilen `results.json` şema doğrulamasından geçmiştir.

## 7. Güncel Doğrulama Durumu

2 Ağustos 2026 tarihinde güncel `main` dalında aşağıdaki kontroller tekrar
çalıştırılmıştır:

| Kontrol | Sonuç |
| --- | --- |
| Python test paketi | `304 passed` |
| Resmi sözleşme doğrulaması | `Contract validation passed` |
| Model manifesti | 22/22 dosya boyut ve SHA-256 doğrulaması başarılı |
| Flutter statik analiz | Hata yok |
| Flutter testleri | 3/3 başarılı |
| Android release derlemesi | Başarılı |
| T4 yüksek çözünürlük çalışması | 468 sn, geçerli `results.json` |
| T4 240p çalışması | 326 sn, geçerli `results.json` |

Python testlerinde yalnız Starlette `TestClient` ile ilgili üçüncü taraf kullanım
uyarısı bulunmaktadır; test sonucu veya üretim çalışma yolunda hata oluşturmamaktadır.

## 8. Çalıştırma ve Yeniden Üretim

### Model dosyalarını doğrulama

```powershell
python scripts/manage-weights.py download
python scripts/manage-weights.py verify
```

### Yerel doğrulama

```powershell
python scripts/validate_contract.py
python -m pytest tests -q
```

### Resmi Docker çağrısı

```bash
docker run --rm --gpus all \
  -v "$(pwd)/input:/app/data/input" \
  -v "$(pwd)/output:/app/data/output" \
  teknofest-2026/5g-yol-guvenligi:latest
```

Girdi `/app/data/input/video.mp4`, çıktı
`/app/data/output/results.json` yolundadır.

### Mobil uygulama doğrulaması

```powershell
cd apps/final_mobile
flutter pub get
flutter analyze
flutter test
flutter build apk --release `
  --dart-define=FINAL_BACKEND_URL=http://VM_IP:8080
```

## 9. Final Ortamında Tamamlanan ve Ortama Bağlı Adımlar

Kaynak kod tarafında mobil akış, backend API, Docker çağrısı, resmi JSON şeması,
T4 süre doğrulaması ve iki çözünürlükte referans değerlendirme tamamlanmıştır.
Final ortamına bağlı aşağıdaki değerler kaynak koddan bilinçli olarak ayrılmıştır:

- Open Gateway istemci kimliği/sırrı ve yetkilendirme URL'leri
- Organizasyon tarafından sağlanacak HLS akış URL'si
- Final günü kullanılacak MSISDN ve QoD profilinin canlı ağ doğrulaması
- VM ağ güvenlik duvarı ve dış erişim ayarları

Bu bilgiler `services/final_backend/final-backend.env` üzerinden çalışma anında
verilir. Örnek yapılandırma sürüm kontrolündedir; gerçek erişim bilgileri sürüm
kontrolüne alınmaz.

## 10. İlgili Dokümanlar

- [Sistem mimarisi](ARCHITECTURE.md)
- [Model envanteri](MODEL_REGISTRY.md)
- [Resmi çıktı şeması](OUTPUT_SCHEMA.md)
- [Final operasyon rehberi](FINAL_OPERATIONS.md)
- [Test ve doğrulama kapsamı](VALIDATION.md)
