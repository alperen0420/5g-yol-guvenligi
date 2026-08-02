# 5G ve Yapay Zeka ile Akıllı Yol Güvenliği

Bu depo, TEKNOFEST final senaryosu için mobil istemci, Open Gateway entegrasyon backend'i ve tek videolu yapay zeka çıkarım hattını içerir. Resmi yapay zeka çalıştırma yolu Docker içindeki `python main.py` komutudur.

## Kapsam

Sistem aşağıdaki çıktıları üretir:

- Araç tipi, renk, plaka ve birleşik güven skoru
- Sürücü eylemleri: arkaya bakma, esneme, sigara içme, su içme, telefonla konuşma, slalom, etrafa bakınma ve emniyet kemeri ihlali
- Kabin nesneleri: Teknocan ve bilgisayar
- Yolcu konumları: arka koltuk 1, arka koltuk 2 ve ön koltuk

Çıktı şeması ve tüm etiketler [docs/OUTPUT_SCHEMA.md](docs/OUTPUT_SCHEMA.md) dosyasında tanımlıdır.

## Mimari

`main.py`, resmi giriş ve çıkış yollarını yönetir. Çalışma sırası aşağıdaki gibidir:

1. `weights_manifest.json` içindeki ağırlıklar Hugging Face deposundan alınır ve SHA-256 ile doğrulanır.
2. 1080p üzerindeki girişler 1080p sınıfına normalize edilir; kısa kenarı en fazla 480 piksel olan düşük bant genişliği girişleri hafif Real-ESRGAN ile iyileştirilir.
3. `offline_runner` ana araç takibini, algılayıcıları, zamansal birleştirmeyi ve hareket analizini yürütür.
4. Düşük çözünürlükte plaka seçicisi ana araç izini doğal karelere ölçekleyerek sahne dengeli OCR uzlaşısı üretir; araç özeti, kemer ve yolcu seçicileri aynı izi kullanarak zamansal olay kayıtları oluşturur.
5. `teknofest_results` tüm olayları resmi `results.json` sözleşmesine dönüştürür.
6. FastAPI backend'i MP4 yüklemesini kabul eder, final Docker imajını GPU ile çalıştırır ve işlem durumunu sunar.
7. Flutter uygulaması Number Verification, QoD, HLS kaydı, yükleme ve sonuç görüntüleme akışını yönetir.

Modül sorumlulukları için [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), ağırlık envanteri için [docs/MODEL_REGISTRY.md](docs/MODEL_REGISTRY.md) dosyalarına bakınız. Son teknik yayın sonrasında yapılan geliştirmeler ve ölçüm sonuçları [docs/GELISTIRME_VE_DOGRULAMA_GUNLUGU.md](docs/GELISTIRME_VE_DOGRULAMA_GUNLUGU.md) içinde toplu olarak açıklanmıştır.

## Proje Yapısı

```text
main.py                         Resmi tek-video giriş noktası
src/pipeline/delivery/          Model yerleşimi, araç/kemer/yolcu seçicileri ve JSON dışa aktarımı
src/pipeline/runtime/           Algılama, takip, hareket, hız ve davranış bileşenleri
src/final_backend/              Open Gateway ve Docker çalıştırma API'si
services/final_backend/         VM servisi, ortam şablonu ve kurulum betikleri
apps/final_mobile/              Flutter tabanlı Android final uygulaması
configs/runtime.yaml            Çalışma zamanı yapılandırması
weights_manifest.json           Ağırlık kaynakları, boyutları ve SHA-256 değerleri
scripts/manage-weights.py       Ağırlık indirme ve doğrulama aracı
tests/                          Birim ve teslim sözleşmesi testleri
docs/                           Mimari, çıktı şeması ve doğrulama dokümanları
```

Ham video, yerel ağırlık, geçici çıktı ve kişisel yapılandırma dosyaları Git'e dahil edilmez.

## Final Demo Akışı

1. Mobil uygulama, backend üzerinden Open Gateway Authorization Code akışını başlatır.
2. Number Verification sonucu `true` olmadan korumalı işlemler kullanılamaz.
3. Backend, aynı doğrulanmış oturumla Quality on Demand oturumu oluşturur.
4. Uygulama HLS akışını oynatır, QoD durumuna göre varyant seçer ve MP4 kaydı üretir.
5. MP4 Android paylaşım menüsüyle Lifebox'a aktarılabilir ve multipart olarak backend'e yüklenir.
6. Backend hızlıca `202 Accepted` döndürür; tek GPU işi sıraya alınır.
7. Mobil uygulama `QUEUED`, `PROCESSING`, `DONE` ve `FAILED` durumlarını izler.
8. Tamamlanan araç bilgisi, tespit listesi ve ham `results.json` uygulamada gösterilir.

VM kurulumu ve final prova adımları [docs/FINAL_OPERATIONS.md](docs/FINAL_OPERATIONS.md) içinde açıklanmıştır.

## Docker ile Çalıştırma

Gereksinimler: Docker Engine, NVIDIA Container Toolkit ve erişilebilir Hugging Face model deposu.

```powershell
$env:DOCKER_BUILDKIT = "1"
docker build -t teknofest-2026/5g-yol-guvenligi:latest .

docker run --rm --gpus all `
  -v "${PWD}\video.mp4:/app/data/input/video.mp4:ro" `
  -v "${PWD}\output:/app/data/output" `
  teknofest-2026/5g-yol-guvenligi:latest
```

Model deposu erişim anahtarı gerektiriyorsa anahtar dosyasını Git dışında tutarak derleme sırasında Docker secret olarak verin:

```powershell
$env:DOCKER_BUILDKIT = "1"
docker build --secret id=hf_token,src=.hf_token -t 5g-yol-guvenligi:latest .
```

Başarılı çalıştırma sonunda çıktı `/app/data/output/results.json` yolunda oluşur.

Tesla T4 doğrulamasında 3840x2160 çözünürlüklü yaklaşık 114 saniyelik bir giriş,
resmi konteyner sözleşmesiyle 468 saniyede tamamlanmıştır. Ön işleme, 4K girdiyi
bir kez 1080p sınıfına getirerek tüm alt modellerin aynı analiz videosunu
kullanmasını sağlar. 720p ve 1080p girdiler yeniden kodlanmaz; 240p sınıfındaki
girdiler ise model doğruluğu için en fazla 1280x720 çözünürlüğe iyileştirilir.
Bu girdilerde görünüşe dayalı modeller iyileştirilmiş videoyu kullanırken plaka
karakterleri aynı zaman damgalarındaki doğal karelerden okunur. T4 üzerinde 240p
sınıfındaki yaklaşık 114 saniyelik doğrulama girdisi, doğal çözünürlük plaka
uzlaşısı dahil yaklaşık 326 saniyede tamamlanmıştır.

## Yerel Geliştirme Ortamı

Python 3.11 kullanın. PyTorch kurulumu işletim sistemi ve GPU sürücüsüne göre değiştiği için önce uygun PyTorch paketini kurun; CUDA 12.1 için örnek komut aşağıdadır.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --index-url https://download.pytorch.org/whl/cu121 torch==2.4.1+cu121 torchvision==0.19.1+cu121
pip install -r requirements-dev.txt
pip install -e .

python scripts/manage-weights.py download
python scripts/manage-weights.py verify
python run_inference.py --input .\video.mp4 --output-dir .\out
```

CPU kurulumu için PyTorch'un uygun CPU wheel'ini kullanın. Model ağırlıkları `weights_manifest.json` aracılığıyla doğrulanır; ağırlık dosyaları kaynak kod deposunda tutulmaz.

## Test ve Doğrulama

```powershell
python scripts/validate_contract.py
python -m pytest tests -q
```

GitHub Actions, resmi giriş/çıkış yollarını, Docker sözleşmesini, JSON dışa aktarımını ve yardımcı ROI hesaplarını her push'ta denetler. Doğrulama kapsamı [docs/VALIDATION.md](docs/VALIDATION.md) içinde açıklanmıştır.

## Çıktı

Resmi çıktı tek bir JSON dosyasıdır:

```text
/app/data/output/results.json
```

Örnek yapı:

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

Alanların geçerli değerleri [docs/OUTPUT_SCHEMA.md](docs/OUTPUT_SCHEMA.md) dosyasında tanımlanmıştır.
