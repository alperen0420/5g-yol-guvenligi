# Faz 2 Colab Fine-Tune Notebook Tasarımı

Tarih: 7 Ağustos 2026

## 1. Amaç

Tek bir Google Colab notebook'u, organizasyonun sağladığı Faz 2 yüksek/düşük
kalite videolarını ve ground truth JSON dosyasını kullanarak mevcut çıkarım
hattına üç küçük domain adaptörü eğitecektir. Kullanıcı yalnız notebook'u Colab
GPU çalışma zamanında çalıştıracaktır. Veri hazırlama, eğitim, değerlendirme,
grafik üretimi ve model paketleme notebook içinde tamamlanacak; bütün kalıcı
çıktılar Google Drive'a yazılacaktır.

Notebook kaynak kod deposunda şu yolda bulunacaktır:

```text
notebooks/faz2_finetune_colab.ipynb
```

## 2. Yarışma Davranışı

Finalde aynı Faz 2 içeriğinin yüksek kalite, düşük kalite ve stream kaydı
sürümleri kullanılacaktır. Fine-tune bu görsel içeriğe domain adaptation
uygulayabilir. Ancak aşağıdaki bilgiler model girdisi olmayacaktır:

- video dosyasının adı,
- mutlak zaman damgası,
- ground truth olay sırası,
- sabit plaka veya sabit araç kimliği.

Bu kısıtlama, stream kaydındaki başlangıç kayması, codec farkı ve kare kaybına
rağmen modelin olayı görüntü/hareket kanıtıyla tanımasını sağlar.

Resmi olay tekilleştirme kuralı:

```text
Aynı ana araç + aynı etiket + aynı kesintisiz görünürlük bölümü = tek olay
```

Etiket kaybolup bağımsız biçimde yeniden görünürse yeni olay oluşturulur. Aynı
anda farklı etiketler mevcutsa bütün etiketler korunur.

## 3. Notebook Girdileri

Notebook Google Drive'ı aşağıdaki köke bağlar:

```text
MyDrive/TEKNOFEST_FAZ2_FINETUNE/
```

Zorunlu girdi:

```text
input/faz2_gt.json
```

Video girdileri iki şekilde alınabilir:

1. Drive'da `input/faz2_1080p.mp4` ve `input/faz2_240p.mp4` varsa bunlar
   kullanılır.
2. Dosyalar yoksa yapılandırılan Faz 2 HLS master playlist'inden iki varyant
   FFmpeg ile indirilir.

GT içeriği notebook'a veya public repoya gömülmez. Notebook JSON şemasını,
zorunlu araç alanlarını, etiket sözlüğünü, zaman aralığını ve video süresini
çalışma başında doğrular.

## 4. Colab Ortamı

Notebook şu işlemleri otomatik yapar:

1. Google Drive'ı bağlar.
2. NVIDIA GPU ve CUDA kullanılabilirliğini doğrular.
3. Public GitHub reposunu `/content/5g-yol-guvenligi` altına klonlar.
4. Kullanılan Git commit SHA değerini çalışma manifestine yazar.
5. Minimal eğitim bağımlılıklarını kurar.
6. `weights_manifest.json` içindeki gerekli ağırlıkları public Hugging Face
   deposundan indirip SHA-256 ile doğrular.
7. Rastgelelik kaynakları için sabit seed ayarlar.

Varsayılan çalışma ortamı Colab T4'tür. Eğitimde mixed precision, gradient
accumulation ve sınırlı batch boyutu kullanılır. Notebook A100/L4 üzerinde de
aynı akışla çalışabilir.

## 5. Veri Hazırlama

### 5.1 Olay grupları

Her GT satırı benzersiz bir `event_id` alır. Aynı olayın 1080p ve 240p örnekleri
aynı gruba bağlıdır. Yakın kareler bağımsız gözlem sayılmaz.

Örnek manifest kaydı:

```json
{
  "event_id": "event_012",
  "source_group": "faz2",
  "roi_type": "driver",
  "labels": ["sigara_icme"],
  "high_clip": "...",
  "low_clip": "..."
}
```

### 5.2 Ana araç ve ROI üretimi

Mevcut araç algılama/takip bileşenleri kullanılarak ana araç izi çıkarılır.
Her etiket uygun ROI türüne yönlendirilir:

| Etiket grubu | ROI/özellik |
| --- | --- |
| Telefon, sigara, su, esneme, arkaya/etrafa bakma, kemer | Sürücü yüzü ve üst gövde klibi |
| Teknocan, bilgisayar, yolcular | Ana araç kabin klibi |
| Slalom | Normalize araç iz/yön dizisi |

Geçersiz, görüntü dışında veya çok küçük ROI eğitim örneğine zorla eklenmez.
Atlanan örnek, sebebiyle birlikte veri kalite raporuna yazılır.

### 5.3 Pozitif ve negatif örnekleme

- Her olay merkezi çevresinde kısa temporal klipler üretilir.
- Temporal jitter ile merkez sınırlı ölçüde kaydırılır.
- GT olaylarından güvenli uzaklıktaki bölgeler normal/negatif örnek sağlar.
- Başka bir etiketin pozitif olduğu pencere, yalnız o pencerede bulunmayan
  sınıflar için negatif olabilir.
- Eşzamanlı GT etiketleri tek bir çok-etiketli hedef vektöründe korunur.
- Negatif pencereler GT çevresindeki koruma aralığından seçilmez.

Notebook çıkarılan crop'lar için contact sheet ve veri dağılımı tablosu üretir.
Eğitim etkileşim gerektirmeden devam eder; şüpheli/atlanmış örnekler raporda
ayrıca listelenir.

### 5.4 Kalite ve stream augmentasyonları

Eğitim sırasında aşağıdaki dönüşümler rastgele uygulanır:

- H.264 benzeri blok/sıkıştırma bozulması,
- downscale/upscale,
- hafif bulanıklık ve keskinlik değişimi,
- parlaklık, kontrast ve renk kaybı,
- temporal başlangıç kayması,
- kare atlama ve değişken örnekleme,
- sınırlı crop/ölçek kayması.

Geometrik dönüşümler yüz/koltuk yönünü bozacak yatay çevirme uygulamaz.

## 6. Eğitilecek Modeller

### 6.1 Sürücü eylemi adaptörü

Çıktılar:

```text
telefonla_konusma
sigara_icme
su_icme
esneme
arkaya_bakma
etrafa_bakinma
emniyet_kemeri_ihlali
```

Mevcut MobileNetV3 tabanlı sürücü modeli başlangıç ağırlığı olarak kullanılır.
Eğitim iki aşamalıdır:

1. Görsel omurga dondurulur, yeni çok etiketli temporal başlık eğitilir.
2. Son MobileNetV3 bloğu düşük öğrenme oranıyla açılarak Faz 2 verisi üzerinde
   fine-tune edilir.

Kayıp, sınıf dengesini gözeten BCE/Focal Loss ile 1080p-240p tutarlılık
kaybının toplamıdır.

### 6.2 Kabin ve yolcu adaptörü

Çıktılar:

```text
teknocan
bilgisayar
arka_koltuk_1
arka_koltuk_2
on_koltuk
```

Mevcut CLIP/kabin/yüz bileşenlerinin görsel özellikleri bir temporal çok-etiketli
başlığa aktarılır. İlk aşamada CLIP omurgası dondurulur. İkinci aşamada son
görsel projeksiyon/bloğun yalnız düşük öğrenme oranıyla güncellenmesine izin
verilir. Mevcut nesne ve yüz skorları yardımcı özellik olarak kullanılır; tek
başına resmi olay üretmez.

### 6.3 Slalom hareket adaptörü

Girdiler:

- normalize yanal konum,
- heading değişimi,
- yön tersine dönüş sayısı,
- salınım genliği,
- hareket sürekliliği,
- mevcut rapid/heading/slalom skorları.

Bu diziler küçük bir temporal MLP tarafından değerlendirilir. Pozitif slalom
penceresi ile videonun normal hareket pencereleri kullanılır. Mutlak zaman veya
kare numarası özellik olarak verilmez.

### 6.4 Fine-tune edilmeyecek bileşenler

Araç tipi, renk ve plaka modelleri Faz 2 GT'de yalnız tek araç, tek renk ve tek
plaka bulunduğu için fine-tune edilmez. Bu modellerin mevcut doğru sonuçları
regresyon kontrolüyle korunur.

## 7. Eğitim ve Model Seçimi

- Aynı `event_id` altındaki yüksek/düşük kalite örnekleri farklı splitlere
  düşmez.
- İki veya daha fazla olay örneği bulunan sınıflarda olay-gruplu çapraz
  doğrulama uygulanır.
- Tek örnekli sınıflar için bağımsız validation başarısı iddia edilmez; bunlar
  pretrained özellikler, augmentasyon ve bütün veriyle final adaptasyon kullanır.
- Head warm-up ve son-blok fine-tune aşamalarında ayrı öğrenme oranları vardır.
- Early stopping, gradient clipping ve en iyi checkpoint kaydı kullanılır.
- Hiperparametre seçimi tamamlanınca final checkpoint bütün Faz 2 olaylarıyla
  yeniden eğitilir.

## 8. Tam Video Çıkarımı ve Tekilleştirme

Fine-tuned adaptörler 1080p ve 240p videoların tamamında kayan temporal pencere
ile çalıştırılır. Model skorları ana araç iziyle ilişkilendirilir.

Olay üretimi:

1. Başlangıç ve bitiş için histerezis eşikleri uygulanır.
2. Minimum ardışık gözlem koşulu aranır.
3. Aynı etiketin kesintisiz pencereleri tek episode olarak birleştirilir.
4. Episode için tek temsilci zaman ve en yüksek güven skoru yazılır.
5. Yeterli zaman boşluğundan sonra yeniden görünen etiket ayrı olay olur.
6. Aynı zaman aralığındaki farklı etiketler birlikte korunur.

## 9. Değerlendirme

Notebook önce mevcut sistemi baseline olarak, sonra fine-tuned adaptörleri
çalıştırır. Değerlendirme aşağıdaki girdilerde yapılır:

1. Faz 2 1080p,
2. Faz 2 240p,
3. Notebook tarafından üretilen stream-benzeri sıkıştırılmış varyant.

Metrikler:

- TP, FP, FN,
- precision, recall, F1,
- sınıf bazlı F1,
- ortalama mutlak zaman hatası,
- araç tipi/plaka/renk regresyon sonucu,
- eğitim ve tam çıkarım süreleri,
- GPU/VRAM özeti.

Resmi olay karşılaştırmasında yapılandırılabilir tolerans kullanılır; varsayılan
değer mevcut Faz 2 değerlendirme aracıyla aynı olan ±2 saniyedir.

## 10. Google Drive Çıktıları

Her çalışma benzersiz UTC zaman damgalı klasöre yazılır:

```text
MyDrive/TEKNOFEST_FAZ2_FINETUNE/runs/<run_id>/
```

Klasör yapısı:

```text
config/
  resolved_config.json
  environment.json
data/
  dataset_manifest.jsonl
  split_manifest.json
  quality_report.json
  contact_sheets/
models/
  faz2_driver_adapter.pt
  faz2_cabin_adapter.pt
  faz2_motion_adapter.pt
  checkpoint_manifest.json
metrics/
  baseline_1080p.json
  baseline_240p.json
  finetuned_1080p.json
  finetuned_240p.json
  stream_variant.json
  comparison.csv
plots/
  training_curves.png
  per_class_f1.png
  confusion_or_multilabel_summary.png
predictions/
  results_1080p.json
  results_240p.json
  results_stream.json
logs/
  notebook.log
  skipped_samples.jsonl
export/
  faz2_finetune_bundle.zip
  MODEL_CARD.md
  SHA256SUMS.txt
```

`LATEST_RUN.txt`, son başarılı çalışma klasörünü gösterir. Her epoch sonunda
Drive'a kurtarma checkpoint'i yazılır; Colab bağlantısı kesilirse notebook aynı
run klasöründen devam edebilir.

## 11. Hata Yönetimi

- GPU yoksa eğitim başlamadan açıklayıcı hata verilir.
- GT/video süre uyumsuzluğu varsa çalışma durdurulur.
- Model ağırlığı SHA doğrulamasından geçmezse eğitim başlamaz.
- Yetersiz ROI sayısında ilgili adaptör başarısız sayılır; sahte örnek üretilmez.
- Drive yazma testi başarısızsa uzun eğitim başlatılmaz.
- Her ana aşama tamamlandığında durum manifesti atomik olarak güncellenir.
- Başarısız çalışma mevcut başarılı checkpoint'leri silmez.

## 12. Başarı Kriterleri

Notebook aşağıdaki koşullar sağlandığında başarılı kabul edilir:

- GT JSON ve iki video doğrulanmıştır.
- Üç adaptör için checkpoint veya açıklanmış fail-closed sonucu üretilmiştir.
- En az sürücü ve kabin adaptörlerinde pretrained modelin son katman/blokları
  Faz 2 verisiyle gerçekten güncellenmiştir.
- Mutlak zaman/video adına bağlı özellik bulunmamaktadır.
- Aynı kesintisiz olay resmi JSON'a bir kez yazılmaktadır.
- Eşzamanlı farklı etiketler kaybolmamaktadır.
- Baseline ve fine-tuned sonuçlar iki çözünürlükte karşılaştırılmıştır.
- Araç tipi, plaka ve renk sonuçlarında regresyon yoktur.
- Bütün modeller, metrikler, grafikler ve loglar Drive'a kaydedilmiştir.
- Export paketinde model SHA-256 değerleri ve kullanılan Git commit'i vardır.

## 13. Tahmini Kaynak Kullanımı

RTX 5070 Ti Laptop GPU üzerinde toplam akışın yaklaşık 3-7 saat sürmesi
beklenmektedir. Colab T4 üzerinde veri hazırlama, eğitim turları ve üç tam video
değerlendirmesiyle yaklaşık 4-8 saat hedeflenir. Colab oturum kesintisine karşı
Drive checkpoint/cache tasarımı zorunludur. Geçici ve kalıcı artefaktlar için
Drive'da en az 20 GB boş alan önerilir.
