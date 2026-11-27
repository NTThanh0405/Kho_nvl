# Thư mục file Excel nguồn

```
data/
├── inbox/     ← BỎ FILE EXCEL MỚI XUẤT TỪ iPOS VÀO ĐÂY
├── archive/   ← file đã nạp xong, Python tự chuyển sang: archive/<YYYY-MM>/<loại báo cáo>/<tên file>
└── failed/    ← file nạp lỗi + <tên file>.error.txt ghi nguyên nhân (sửa xong bỏ lại vào inbox)
```

Chạy `nvl-pipeline run`: lấy mọi file trong `inbox/`, nạp, làm sạch, tính các tháng có dữ liệu mới, rồi chuyển file sang `archive/`.
Đổi vị trí thư mục bằng biến môi trường `NVL_DATA_DIR`.

## 7 file mỗi kỳ (xuất từ iPOS Inventory, giữ nguyên tên/định dạng iPOS)

| # | Báo cáo iPOS | Tên file mẫu | Loại (tự nhận) | Bắt buộc |
|---|---|---|---|---|
| 1 | Chi tiết mua hàng (A11) | `BAO_CAO_CHI_TIET_MUA_HANG_01_11_2026-30_11_2026.xlsx` | A11_PURCHASE | ✅ |
| 2 | Chi tiết nhập kho (A05) | `BAO_CAO_CHI_TIET_NHAP_KHO_….xlsx` | A05_RECEIPT | ✅ |
| 3 | Chi tiết xuất kho (A03) | `BAO_CAO_CHI_TIET_XUAT_KHO_….xlsx` | A03_ISSUE | ✅ |
| 4 | Xuất nhập tồn **chi tiết** (tất cả kho) | `BAO_CAO_XUAT_NHAP_TON_CHI_TIET_….xlsx` | XNT_DETAIL | ✅ |
| 5 | Danh sách công thức chế biến | `Danh_sách_công_thức_chế_biến.xlsx` | BOM | ✅ (nên xuất hằng ngày) |
| 6 | Xuất nhập tồn tổng hợp (A06) | `BAO_CAO_XUAT_NHAP_TON_TONG_HOP_….xlsx` | A06_STOCK | Dự phòng khi thiếu (4) |
| 7 | Processing cost | `PROCESSING_COST.xlsx` | PROCESSING_COST | Không (chỉ lưu tham chiếu) |

- Loại báo cáo và kỳ được đọc từ **nội dung** file (tiêu đề, dòng "Từ ngày… Đến ngày…"), không phụ thuộc tên file.
- Bỏ lại một file đã nạp thì hệ thống nhận ra qua mã SHA-256, bỏ qua và chuyển file đó vào archive.
- File (1)–(4) phải xuất **cùng lúc, sau khi chốt kiểm kê**, với kỳ kết thúc đúng thời điểm kiểm kê.
