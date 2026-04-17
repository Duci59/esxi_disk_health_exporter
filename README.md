# ESXi Disk Health Exporter

[cite_start]**ESXi Disk Health Exporter** là một Prometheus exporter được viết bằng Python, dùng để thu thập dữ liệu sức khỏe SMART của ổ cứng NVMe và SATA/SAS trực tiếp từ các host VMware ESXi[cite: 50, 55].

[cite_start]Điểm nổi bật của công cụ này là khả năng sử dụng vSphere API (cổng 443) để tự động bật dịch vụ SSH trước khi thu thập dữ liệu và tự động tắt SSH ngay sau khi hoàn thành, giúp đảm bảo an toàn bảo mật cho hệ thống[cite: 56, 58].

---

## 🚀 Tính năng chính

- [cite_start]**Tự động quản lý SSH:** Tự động kiểm tra, bật và tắt dịch vụ SSH trên ESXi host thông qua vSphere API[cite: 58].
- [cite_start]**Hỗ trợ đa dạng ổ cứng:** Thu thập metrics chi tiết cho cả NVMe (Nhiệt độ, tuổi thọ % Used, Media Errors,...) và SATA/SAS (Health Status, Reallocated sectors,...)[cite: 62, 64].
- [cite_start]**An toàn bảo mật:** Nếu SSH đã được bật sẵn trước khi collect, exporter sẽ giữ nguyên trạng thái đó và không tắt SSH sau khi hoàn tất[cite: 59].
- [cite_start]**Hỗ trợ chạy dưới dạng Systemd:** Giúp công cụ hoạt động ổn định 24/7 trên Linux[cite: 87].

---

## 📋 Metrics thu thập

### NVMe Metrics
- [cite_start]`esxi_nvme_percentage_used`: % tuổi thọ TBW đã dùng[cite: 62].
- [cite_start]`esxi_nvme_media_errors_total`: Tổng số lỗi media (chỉ số quan trọng nhất)[cite: 62].
- [cite_start]`esxi_nvme_composite_temperature_celsius`: Nhiệt độ tổng hợp của ổ cứng[cite: 62].
- [cite_start]Các metrics khác: Spare blocks, TBW/TBR, Read-only mode flag, Reliability degradation flag... [cite: 62]

### SATA/SAS Metrics
- [cite_start]`esxi_sata_health_status`: Trạng thái sức khỏe (1=OK, 0=WARN)[cite: 64].
- [cite_start]`esxi_sata_reallocated_sectors_total`: Số lượng sector bị reallocate[cite: 64].
- [cite_start]`esxi_sata_temperature_celsius`: Nhiệt độ ổ cứng[cite: 64].

---

## 🛠 Hướng dẫn cài đặt

### 1. Yêu cầu hệ thống
- [cite_start]**Python:** 3.8 trở lên[cite: 68].
- [cite_start]**Thư viện:** `paramiko`, `pyVmomi`, `prometheus-client`, `pyyaml`[cite: 68].
- [cite_start]**ESXi:** Phiên bản 6.7 trở lên (Khuyến nghị 7.0+)[cite: 68].
- [cite_start]**Tài khoản:** Cần tài khoản `root` trên ESXi để có quyền quản lý service và đọc SMART data[cite: 68].

### 2. Các bước cài đặt

**Bước 1: Chuẩn bị thư mục và môi trường ảo**
```bash
sudo mkdir -p /opt/esxi-disk-exporter
cd /opt/esxi-disk-exporter

sudo python3 -m venv venv
source venv/bin/activate
sudo ./venv/bin/pip install paramiko pyVmomi prometheus-client pyyaml [cite: 72]
```

**Bước 2: Cấu hình file `esxi_disk_health_config.yml`**
[cite_start]Tạo file cấu hình để khai báo danh sách ESXi hosts[cite: 78]:
```yaml
exporter_port: 9700
collect_interval: 300      # 5 phút quét một lần

esxi_hosts:
  - host: 10.120.120.106
    username: root
    password: "YourPassword1"
```
[cite_start]*Lưu ý: Phân quyền `600` cho file này để bảo vệ mật khẩu[cite: 80].*

**Bước 3: Cài đặt Systemd Service**
[cite_start]Tạo file `/etc/systemd/system/esxi-disk-health-exporter.service`[cite: 86, 87]:
```ini
[Unit]
Description=ESXi Disk Health Exporter for Prometheus
After=network-online.target
Wants=network-online.target

[Service]
User=root
Type=simple
WorkingDirectory=/opt/esxi-disk-exporter
Environment="CONFIG_PATH=/opt/esxi-disk-exporter/esxi_disk_health_config.yml"
ExecStart=/opt/esxi-disk-exporter/venv/bin/python3 /opt/esxi-disk-exporter/esxi_disk_health_exporter.py
Restart=on-failure
RestartSec=30s

[Install]
WantedBy=multi-user.target
```

Kích hoạt service:
```bash
sudo systemctl daemon-reload
sudo systemctl enable esxi-disk-health-exporter
[cite_start]sudo systemctl start esxi-disk-health-exporter [cite: 88]
```

---

## 📊 Tích hợp Prometheus

[cite_start]Thêm job sau vào file `prometheus.yml` của bạn[cite: 91]:

```yaml
scrape_configs:
  - job_name: esxi_disk_health
    scrape_interval: 5m
    scrape_timeout: 60s  # Quan trọng: Cần thời gian để script thực hiện bật/tắt SSH
    static_configs:
      - targets: ['localhost:9700']
```

---

## 💡 Ví dụ Alert Rules (Prometheus)

[cite_start]Dưới đây là một số cảnh báo quan trọng bạn nên thiết lập[cite: 101]:

- **NVMe Media Error:** `esxi_nvme_media_errors_total > 0`
- **Ổ cứng bị khóa Read-Only:** `esxi_nvme_read_only_mode == 1`
- **Tuổi thọ ổ cứng > 80%:** `esxi_nvme_percentage_used > 80`
- **Lỗi kết nối host:** `esxi_disk_collect_success == 0`

---

## 📄 Xử lý sự cố
- [cite_start]**vSphere API connect failed:** Kiểm tra kết nối cổng 443 từ server đến ESXi[cite: 105].
- [cite_start]**SSH enable timeout:** Đảm bảo ESXi cho phép khởi động service từ xa[cite: 105].
- [cite_start]**Skipping RAID device:** Các ổ đĩa qua card RAID logical (như PERC H730) sẽ bị bỏ qua vì không hỗ trợ đọc SMART trực tiếp qua lệnh hệ thống[cite: 69, 105].