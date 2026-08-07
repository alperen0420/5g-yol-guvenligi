# Final Backend VM Kurulumu

Bu servis mobil uygulamadaki Number Verification, QoD, HLS bilgisi, MP4 yükleme,
Docker inference ve sonuç sorgulama akışını `8080/tcp` üzerinden sunar. Open Gateway
istemci sırrı yalnız VM'deki `final-backend.env` dosyasında tutulur.

## Kurulum

```bash
cd ~/5g-yol-guvenligi
bash services/final_backend/install_vm.sh
nano services/final_backend/final-backend.env
sudo systemctl restart final-backend@$USER.service
curl http://127.0.0.1:8080/health
```

VM güvenlik duvarında `8080/tcp` mobil cihazdan erişilebilir olmalıdır. Open Gateway
callback URL'si `http://<VM_IP>:8080/api/auth/callback`, mobil callback ise
`teknofest5g://auth/callback` olarak kaydedilir. Eski `/api/v1/auth/callback` yolu
geriye uyumlu alias olarak çalışmaya devam eder. Yapılandırma dosyası Git tarafından
yok sayılır; erişim belirteçleri ve istemci sırrı kaynak koda yazılmaz.

## Operasyon

```bash
sudo systemctl status final-backend@$USER.service
journalctl -u final-backend@$USER.service -f
```

Backend, `FINAL_AI_IMAGE` ile belirtilen tek final imajını GPU ile çalıştırır ve her
isteği `/data/final-backend/runs/<run-id>` altında izole eder. Aynı anda yalnız bir
inference çalışır; diğer istekler sırada bekler. Süre sınırı varsayılan olarak 600
saniyedir.
