# Model Envanteri

Model dosyalarının kaynak yolu, boyutu ve SHA-256 özeti `weights_manifest.json` içinde tutulur. Çalışma öncesinde `scripts/manage-weights.py verify` ile bu kayıtlar doğrulanabilir.

| İşlev | Bileşen | Model ağırlığı veya yaklaşım |
| --- | --- | --- |
| Araç algılama | Ultralytics adaptörü | `yolov8s.pt` |
| Açık sözlüklü kabin nesnesi | YOLO-World adaptörü | `yolov8s-world.pt` ve CLIP `ViT-B-32.pt` |
| Plaka tespiti | YOLOv11 plaka algılayıcı | `license_plate_yolov11s_morsetechlab.pt` |
| Plaka okuma | PaddleOCR ONNX ve zamansal uzlaşı | PP-OCRv5 tespit ve tanıma modelleri; düşük çözünürlükte doğal karelerden sahne dengeli uzlaşı |
| Sürücü/yüz çapası | InsightFace ve YOLO-Face | `det_10g.onnx`, `yolov10l-face` |
| Telefon | Ultralytics algılayıcı | `yolo26m.pt` |
| Sigara | ROI tabanlı algılayıcı | `cigarette_full_clean_gpu_best.pt` |
| Poz | Ultralytics pose | `yolo11n-pose.pt` |
| Yüz işaret noktaları | MediaPipe | `face_landmarker.task` |
| Yüz yönü | SixDRepNet | `6DRepNet_300W_LP_AFLW2000.pth` |
| Sürücü eylemleri | MobileNetV3 tabanlı sınıflandırıcı | `statefarm_mobilenetv3_small/best.pth` |
| Araç rengi | YOLO sınıflandırıcı | `vehicle_color_classifier/yolov8n_cls_v1/best.pt` |
| Hava durumu | YOLO sınıflandırıcı | `weather_classifier/open_road_weather_v1/best.pt` |
| Emniyet kemeri | YOLO sınıflandırıcı ve seçici | `combined_yolov8n_cls`, `public_yolov8n_cls_40` |
| Düşük çözünürlük iyileştirme | Real-ESRGAN SRVGGNetCompact | `realesr-general-x4v3.pth`; yalnız kısa kenarı en fazla 480 piksel olan girdiler |

Araç tipi, plaka, renk ve davranış çıktıları birden fazla zaman örneğinden birleştirilir. Model dosyaları kaynak koddan ayrıdır; manifest her dosya için beklenen boyut ve SHA-256 değerini içerir.
