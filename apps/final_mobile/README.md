# Final Mobil Uygulama

Flutter tabanli Trafik YZ Android uygulamasi final akisini uc ana ekranda
yonetir:

- `Akis`: Number Verification, QoD, HLS kaydi, MP4 paylasimi ve inference
- `AI Sonucu`: arac bilgisi, kategori filtreli tespitler ve ham `results.json`
- `Izler`: korelasyon kimlikleri, backend olaylari ve hazirlik kontrolu

Uctan uca islem zinciri:

1. Open Gateway Authorization Code ve Number Verification
2. Quality on Demand oturumu
3. HLS oynatma, kalite secimi ve MP4 kaydi
4. Lifebox dahil Android paylasim menusu
5. MP4 yukleme, inference durum takibi ve `results.json` gosterimi

Open Gateway istemci sirri uygulamaya gomulmez; OAuth kod degisimi ve servis
cagrilari VM'deki backend tarafindan yapilir. Oturum belirteci Android guvenli
depolamasinda saklanir.

## Gelistirme

```powershell
flutter pub get
flutter analyze
flutter test
flutter run --dart-define=FINAL_BACKEND_URL=http://10.0.2.2:8080
```

Android emulatoru icin varsayilan backend adresi `http://10.0.2.2:8080`dir.
Fiziksel cihaz veya final VM'i icin adres derleme zamaninda verilmelidir:

```powershell
flutter build apk --release `
  --dart-define=FINAL_BACKEND_URL=http://VM_IP:8080
```

Uygulamadaki sunucu alani calisma aninda da degistirilebilir ve cihazda yerel
olarak saklanir. Release APK su dizinde olusur:

```text
build/app/outputs/flutter-apk/app-release.apk
```
