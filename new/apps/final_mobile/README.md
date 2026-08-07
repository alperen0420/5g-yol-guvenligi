# Final Mobil Uygulama

Flutter tabanlı Trafik YZ Android uygulaması final akışını üç ana ekranda
yönetir:

- `Akış`: Number Verification, QoD, HLS kaydı, MP4 paylaşımı ve inference
- `AI Sonucu`: araç bilgisi, kategori filtreli tespitler ve ham `results.json`
- `İzler`: korelasyon kimlikleri, backend olayları ve hazırlık kontrolü

Uçtan uca işlem zinciri kaynakta açık bir durum makinesiyle korunur:

```text
unverified → verified → qod → recording → uploading → processing → done
```

1. E.164 numarayla Open Gateway Authorization Code ve Number Verification
2. Tek kullanımlık deep-link biletiyle mobil oturum değişimi
3. Tam 300 saniyelik Quality on Demand veya güvenli düşük kalite fallback'i
4. Gerçek HLS segmentiyle throughput ölçümü, kalite seçimi ve MP4 kaydı
5. Lifebox dahil Android paylaşım menüsü
6. HTTP 202 + runId doğrulamalı MP4 yükleme
7. Yalnız aynı runId için inference durum takibi ve `results.json` gösterimi

Open Gateway istemci sırrı uygulamaya gömülmez; OAuth kod değişimi ve servis
çağrıları VM'deki backend tarafından yapılır. Oturum belirteci Android güvenli
depolamasında saklanır. `/health`, backend ile canlı Open Gateway erişimini ayrı
alanlarla bildirir; ikisi de hazır değilken Number Verification başlatılamaz.

## Geliştirme

```powershell
flutter pub get
flutter analyze
flutter test
flutter run --dart-define=FINAL_BACKEND_URL=http://10.0.2.2:8080
```

Android emülatörü için varsayılan backend adresi `http://10.0.2.2:8080`dir.
Fiziksel cihaz veya final VM'i için adres derleme zamanında verilmelidir.
Canlı hazırlık kontrolü, analiz, test, release APK ve SHA-256 üretimi tek komutla
yapılabilir:

```powershell
.\scripts\build_release.ps1 -BackendUrl https://VM_ADRESI
```

Linux/macOS karşılığı:

```bash
./scripts/build_release.sh https://VM_ADRESI
```

Çıktıda `trafik-yz-final-release.apk`, `.sha256` ve
`release-manifest.json` birlikte oluşur. Uygulamadaki sunucu alanı çalışma
anında da değiştirilebilir ve cihazda yerel olarak saklanır.

Galaxy S25 kurulumu ve dört parçalı ekran kanıtı için:

```powershell
.\scripts\capture_s25_evidence.ps1 `
  -ApkPath .\deliverables\trafik-yz-final-release.apk
```

Ayrıntılı kabul ölçütleri
[FINAL_MOBILE_ACCEPTANCE.md](../../docs/FINAL_MOBILE_ACCEPTANCE.md) dosyasındadır.
