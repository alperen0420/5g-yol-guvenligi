# Doğrulama

## Statik Sözleşme Kontrolü

```powershell
python scripts/validate_contract.py
```

Bu komut resmi Docker taban görüntüsünü, ağırlık manifestini, resmi giriş/çıkış yollarını ve gerekli dokümantasyon dosyalarını denetler. Model ağırlıklarını indirmez veya video işlemez.

## Birim ve Sözleşme Testleri

```powershell
python -m pytest tests -q
```

Özellikle aşağıdaki kontroller kapsanır:

- `/app/data/input/video.mp4` giriş ve `/app/data/output/results.json` çıkış yolları
- Ana çalışma hattının model hazırlama, inference, yolcu ve kemer seçicilerini çağırma sırası
- Araç bilgisi ve tespitlerin resmi JSON alanlarına dönüşümü
- Geçersiz araç tipi, renk, etiket ve güven değerlerinin reddedilmesi
- Dockerfile'ın model ağırlıklarını kaynak koddan kopyalamak yerine manifest tabanlı indirme kullanması
- Sigara ROI yardımcılarının sınır ve yön hesapları

GitHub Actions iş akışı bu testlerin sözleşme odaklı alt kümesini her push ve pull request'te çalıştırır.
