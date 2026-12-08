# MAPQT — Trợ lý tự động hóa Project QT

Trợ lý tự động hóa cho **Project QT** xây dựng trên **[MaaFramework](https://github.com/MaaXYZ/MaaFramework) `v5.16.1`** (Project Interface V2) và vỏ Android **Shizuku / Root** (`MaaFwApp`), tối ưu cho **màn hình dọc `720×1280`**.

## Tính năng nổi bật

- **Hỗ trợ đa server:** `EROLABS (English)`, `EROLABS (繁體中文)` (`com.emm.erolabs`) và `Nutaku (English)` (`com.ignite.qt`), kèm tùy chọn dự phòng `com.emm.gs`.
- **OCR đa ngôn ngữ gọn nhẹ:** Dùng `PP-OCRv6 small` hợp nhất (nhận diện đồng thời EN / 繁體中文 / JA / 简体中文).
- **Màn hình ảo dọc gốc (`720×1280` / `1080×1920`):** Vá trực tiếp `MaaFwApp` để chạy nền không bị méo tỉ lệ 20:9, chế độ xem toàn màn hình tự giữ hướng dọc.
- **Việt hóa 100%:** Giao diện ứng dụng Android và toàn bộ tên/mô tả tác vụ đều có tiếng Việt (hỗ trợ chuyển sang English / 繁體中文).
- **Cài song song với MCCA:** Package ID riêng (`com.aliothmoon.maafw.mapqt`), không xung đột.
- **Cập nhật OTA 1 chạm:** Ký bằng keystore cố định; từ `v0.1.0` trở đi chỉ cần vào **Cài đặt → Cập nhật** (mặc định dùng **GitHub Releases**) để nâng cấp trực tiếp trong app.

## Trạng thái phát triển

| Phiên bản | Phạm vi |
| :--- | :--- |
| **`v0.1.1` (Hiện tại)** | Tách thành **20 nhiệm vụ riêng lẻ chuẩn MAA** trong **6 nhóm** (`Hệ thống`, `Nhận thưởng`, `Cửa hàng`, `Tiêu thể lực`, `PvP & Leo tháp`, `Sự kiện`); hiệu chỉnh thật **bấm `Enter` vào game**, **đóng popup `Close` (`Don't show again today`)**, và toàn bộ nút vào từ sảnh chính (`MailBox`, `Achievements`, `Bonus`, `Shop`, `Summon`, `Friends`, `Main`, `STORY`, `ARENA`, `PORTAL`, `EXPLORE`, `TOWER`). |
| **`v0.1.0`** | Hạ tầng Shizuku + Màn hình ảo dọc `720×1280`, nút chụp ảnh gốc, OTA 1 chạm, `StartApp` / `StopApp`. |
| **`v0.2.0+` (Tiếp theo)** | Hiệu chỉnh các màn hình **bên trong** từng chế độ từ ảnh chụp `720×1280` thật (Hộp thư, Bạn bè, Nhiệm vụ, Shop, Summon, Story, Portal, Explore, Arena, Grand Arena, Tower, Dungeons, Invasion, Event). |

## Cài đặt trên Android (Shizuku)

1. Cài và khởi động **Shizuku** (hoặc cấp quyền Root).
2. Tải APK từ trang [Releases](https://github.com/CodeingOver/MAPQT/releases):
   - Điện thoại Android thật: `MAPQT-android-arm64-v8a-v*.apk`
   - Giả lập Android x86 trên PC: `MAPQT-android-x86_64-v*.apk`
3. Mở **MAPQT**, cấp quyền Shizuku, chọn **Tài nguyên (Server)** phù hợp (`EROLABS (English)`, `EROLABS (繁體中文)` hoặc `Nutaku (English)`).
4. Trong **Cài đặt → Màn hình ảo**, chọn độ phân giải **`720P (720×1280)`** (mặc định).
5. Khi có phiên bản mới, vào **Cài đặt → Cập nhật** để tải và cài đè ngay trong app.

## Hướng dẫn chụp ảnh `720×1280` để hiệu chỉnh (Giai đoạn 2)

1. Chạy tác vụ **Khởi động game & Điểm danh** ở chế độ mặc định (*Chỉ mở game*) để mở Project QT bên trong **Màn hình ảo `720×1280`**.
2. Dùng tính năng **Chụp màn hình** tích hợp của MAPQT (ảnh gốc chuẩn `720×1280`, không dính tai thỏ/thanh điều hướng) cho các màn hình sau:
   - Màn hình đăng nhập (`Tap to Start`) & 1–2 popup quảng cáo / bảng điểm danh ngày.
   - Sảnh chính (Lobby / Home).
   - Hộp thư (Mail) & màn hình Nhiệm vụ ngày / tuần (Daily / Weekly Quest).
   - Cửa hàng (Shop) có gói quà miễn phí / màn hình Triệu hồi miễn phí.
   - Màn hình chọn ải có nút Quét (`Sweep`/`Raid`), màn hình trong trận có nút `Auto` và màn hình thắng trận (`Victory`).
   - Đấu trường (`Arena`), Boss và Tháp (`Tower`) (chọn đối thủ, nút khiêu chiến, màn hình kết quả).
3. Xuất ZIP ảnh chụp và gửi lại để cập nhật pipeline qua bản OTA tiếp theo.

## Phát triển & Kiểm thử cục bộ

```bash
git submodule update --init --recursive
python3 -m pip install "maafw==5.16.1"
python3 ./tools/install.py --resource-only v0.1.0
python3 ./tools/ci/check_resource.py ./install/resource/base/ ./install/resource/erolabs/
python3 ./tools/ci/check_resource.py ./install/resource/base/ ./install/resource/erolabs_tw/
python3 ./tools/ci/check_resource.py ./install/resource/base/ ./install/resource/nutaku/
```

## Giấy phép

Phát hành theo giấy phép [LICENSE](./LICENSE).