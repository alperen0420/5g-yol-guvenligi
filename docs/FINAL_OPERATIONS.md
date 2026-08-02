# Final Operasyon Rehberi

Bu rehber, yarışma VM'i üzerinde backend, mobil uygulama ve sabit yapay zeka
imajının hazırlanması için operasyon sırasını tanımlar. Parola, istemci sırrı,
erişim belirteci ve kişisel telefon numarası kaynak depoya yazılmaz.

## 1. Yapay Zeka İmajı

İmaj VM üzerinde ve zorunlu ad önekiyle oluşturulur:

```bash
git clone https://github.com/alperen0420/5g-yol-guvenligi.git
cd 5g-yol-guvenligi
DOCKER_BUILDKIT=1 docker build \
  -t teknofest-2026/5g-yol-guvenligi:latest .
```

Resmi dosya sözleşmesi:

```text
Girdi:  /app/data/input/video.mp4
Çıktı:  /app/data/output/results.json
Komut:  python main.py
```

Yerel smoke test:

```bash
mkdir -p /tmp/teknofest-output
docker run --rm --gpus all \
  -v /absolute/path/video.mp4:/app/data/input/video.mp4:ro \
  -v /tmp/teknofest-output:/app/data/output \
  teknofest-2026/5g-yol-guvenligi:latest
test -s /tmp/teknofest-output/results.json
```

1080p üzerindeki girişler konteyner içinde en-boy oranı korunarak bir kez 1080p
sınıfına normalize edilir. CUDA decode/scale ve NVENC kullanılabilir değilse CPU
kodlama yoluna kontrollü geçiş yapılır. Tesla T4 üzerinde 3840x2160 çözünürlüklü,
yaklaşık 114 saniyelik doğrulama girdisi resmi komutla 468 saniyede tamamlanmış;
`results.json` şema kontrolünden geçmiştir.

Kısa kenarı en fazla 480 piksel olan girdilerde hafif Real-ESRGAN iyileştirmesi
uygulanır. Görünüş ve kabin modelleri iyileştirilmiş kareleri kullanırken plaka
karakterleri aynı zaman damgalarındaki doğal karelerden, ana araç track'leri
üzerinden tekrar okunur. Yaklaşık 114 saniyelik 240p doğrulama girdisi bu çift
yol dahil Tesla T4 üzerinde yaklaşık 326 saniyede tamamlanmıştır.

İmaj kimliği ve bütünlük bilgisi değişiklik dondurma işleminden hemen önce
kaydedilir:

```bash
docker image inspect teknofest-2026/5g-yol-guvenligi:latest \
  --format '{{.Id}} {{json .RepoDigests}}'
```

## 2. Backend Servisi

```bash
bash services/final_backend/install_vm.sh
nano services/final_backend/final-backend.env
sudo systemctl restart final-backend@$USER.service
curl --fail http://127.0.0.1:8080/health
```

`final-backend.env` içinde aşağıdaki değerler güvenli kanaldan sağlanır:

```text
OPEN_GATEWAY_BASE_URL
OPEN_GATEWAY_CLIENT_ID
OPEN_GATEWAY_CLIENT_SECRET
OPEN_GATEWAY_CALLBACK_URL
FINAL_FRONTEND_URL
FINAL_ALLOWED_ORIGINS
```

Callback URL, Open Gateway portalına kaydedilen URL ile karakter karakter aynı
olmalıdır. Backend, OAuth kod değişimini HTTP Basic Auth ile yapar; Number
Verification ve QoD çağrılarında Bearer token ile aynı `x-correlator` değerini
kullanır.

## 3. Android Uygulaması

Final VM adresi kaynak koda yazılmadan release APK'ye aktarılır:

```powershell
cd apps\final_mobile
flutter pub get
flutter analyze
flutter test
flutter build apk --release `
  --dart-define=FINAL_BACKEND_URL=http://VM_IP:8080
```

APK yolu:

```text
apps/final_mobile/build/app/outputs/flutter-apk/app-release.apk
```

## 4. Uçtan Uca Prova

1. Telefon mobil veri bağlantısındayken Number Verification tamamlanır.
2. Uygulamada doğrulanmış numara, flow ID ve correlation ID görülür.
3. QoD oluşturma çağrısı HTTP 201 döndürür; session ID ve QoS durumu görülür.
4. HLS akışı açılır ve video beş dakikadan kısa sürede MP4 olarak kaydedilir.
5. MP4 paylaşım menüsünden Lifebox'a aktarılır.
6. Aynı dosya backend'e yüklenir; HTTP 202 ve run ID alınır.
7. Durum `PROCESSING` sonrasında `DONE` olur; hata halinde `FAILED` açıklaması görülür.
8. Araç kartı, tespitler ve ham JSON mobil ekranda açılır.
9. Yarışma Web UI'sında aynı final imajı çalıştırılır.
10. Live Output `EXECUTION COMPLETED - status: SUCCESS` gösterir ve
    `results.json` Execution ekranından açılır.

## 5. Dondurma Kontrolü

- VM'de yalnız `teknofest-2026/5g-yol-guvenligi:latest` final imajı bırakılır.
- İmaj kimliği kayıt altına alınır ve son değişiklik tarihinden sonra yeniden build edilmez.
- Open Gateway sırları yalnız izinleri `600` olan VM ortam dosyasında bulunur.
- Git çalışma ağacı ve HF model manifesti doğrulanır.
- 1080p, 240p ve HLS kaydı aynı imajla ve video başına on dakikanın altında çalıştırılır.
- 1080p üzerindeki girdilerde logdaki `video_normalization` ve toplam `delivery` süreleri kontrol edilir.
