# Thiết kế database kho NVL – NYNA Coffee (schema nvl_raw + nvl, không nhập tay, xử lý bằng Python)

**Nguồn dữ liệu**
- iPOS Inventory (**chỉ file Excel**): A11 mua hàng, A05 nhập kho, A03 xuất kho, **XNT chi tiết** (A06 XNT tổng hợp chỉ để dự phòng), danh sách công thức. Processing cost chỉ lưu tham chiếu.
- FABi DWH (schema `dwh`, nằm cùng database): dữ liệu bán hàng, dùng để tính phần NVL bị trừ.

**Cách chia việc**
- PostgreSQL chỉ lưu dữ liệu.
- Toàn bộ chuẩn hoá, làm sạch và tính toán chạy trong Python, ở package `nvl_pipeline` (pandas + psycopg 3).

## 1. Hai schema

| Schema | Nội dung | Ai ghi | Ai đọc |
|---|---|---|---|
| `nvl_raw` (8 bảng) | `load_batch` là nhật ký nạp, mỗi file Excel một dòng, có SHA-256 để chặn nạp trùng file. Bảy bảng còn lại chứa dữ liệu thô, mỗi báo cáo một bảng, mọi cột để text, giữ `sheet_name` và `row_no` để truy về đúng dòng trong file gốc. | `nvl_pipeline load` | Python |
| `nvl` (17 bảng, view làm sau) | Danh mục, công thức có phiên bản, các bảng phát sinh đã làm sạch, các kết quả tính toán | `nvl_pipeline build`, `nvl_pipeline month` | Power BI, truy vấn báo cáo |

Khoá của các bảng danh mục là **mã gốc của iPOS** (text), không dùng id tự tăng. Nhờ vậy Python đọc ghi trực tiếp, Power BI nối bảng theo mã.

**Không có bảng hay cột nào phải nhập tay.** Mọi giá trị đều do Python suy ra từ file Excel iPOS và `dwh` của FABi:

| Trước đây phải nhập tay | Giờ Python tự làm |
|---|---|
| `fabi_store_id` (ghép kho với cửa hàng) | So **tên kho với tên cửa hàng** trong `dwh.dim_store`: bỏ dấu, bỏ "NYNA/Coffee/–", không phân biệt hoa thường. Không khớp tên thì ghép **theo bill**: mã "Xuất bán POS" trong A03 = `dwh.fact_sales.sale_id`. Kho tổng không ghép. Kết quả ghi ở `store_map_method` (NAME/BILL) |
| Giá tồn đầu kỳ (`material_cost_override`, đã bỏ bảng) | Thứ tự: giá BQ tháng trước → giá mua trong tháng → lần mua gần nhất **trước** kỳ → lần mua đầu tiên **sau** kỳ → cộng giá NVL theo công thức → `NO_PRICE` (vẫn có số lượng, chỉ thiếu giá trị) |
| `material_class` | Theo quy tắc: EXPENSE > SEMI > RESALE > PACKAGING (tên có cốc, nắp, ống hút, túi…) > INGREDIENT (có trong công thức) > SUPPLY |
| `is_main_supplier` | Theo từng NVL: NCC có tổng tiền mua lớn nhất, ghi ở `fact_purchase_line.main_supplier_code` |
| Quy đổi `manual` | Thêm nguồn `name`: đọc quy cách trong tên hàng, vd "HỘP 1,2 KG" → 1 hộp = 1.200 g |
| `shelf_life_days` | Bỏ (iPOS không có dữ liệu hạn dùng) |
| `fabi_item_id` | = mã món iPOS. FABi và iPOS dùng chung mã ITEM-xxxx |

### `nvl_raw`
`load_batch` · `purchase_detail` (A11) · `receipt_detail` (A05) · `issue_detail` (A03) · **`stock_ledger_detail` (XNT chi tiết)** · `stock_summary` (A06, dự phòng) · `recipe` · `processing_cost`

### `nvl`

| Nhóm | Bảng |
|---|---|
| Nhóm | Bảng (17) |
|---|---|
| Danh mục (7) | `dim_warehouse`, `dim_uom`, `dim_material` (gồm cả nhóm hàng), `unit_conversion`, `dim_supplier`, `dim_product`, `dim_doc_type` |
| Công thức (3) | `bom_header` (gồm mảng kho áp dụng `warehouse_codes`), `bom_line` (định lượng theo **phiên bản**: `version_no`, `valid_from_ts`/`valid_to_ts`, `qty_base`), `bom_validity` |
| Phát sinh (3) | `fact_stock_movement` (A05 + A03), `fact_purchase_line` (A11 + chỉ số giá), `fact_stock_period` (tồn kỳ từ XNT chi tiết/A06 **kèm tiêu hao thực tế vs định mức theo kỳ kiểm kê**) |
| Kết quả tính (4) | `fact_valuation`, `fact_theoretical_usage`, `fact_transfer`, `fact_stock_daily` |

**Đã gộp so với bản 24 bảng** (số liệu chạy thử giữ nguyên 100%):
- `dim_item_group` → cột `item_group_name` trong `dim_material`.
- `bom_scope` → mảng `warehouse_codes` trong `bom_header`.
- `bom_version` → các cột `valid_from_ts`, `valid_to_ts`, `content_hash` trong `bom_line`.
- `fact_period_usage` → các cột tính trong `fact_stock_period`, vì cùng mức chi tiết kỳ × kho × NVL.
- `fact_usage_compare` → bỏ bảng; khi làm view sẽ có view so sánh định mức với iPOS.
- `dq_issue` → bỏ bảng. Lỗi dữ liệu sẽ do AI agent tìm (xem mục 7).
- Toàn bộ view sẽ làm ở bước sau.

**Khoá dòng bán FABi** là bộ ba `(fabi_sale_key, fabi_item_id, item_seq)`, đúng với khoá của `dwh.fact_sale_items`.

## 2. Cấu trúc code và vận hành

Xem `README.md` ở thư mục gốc dự án.

## 3. Quy tắc nghiệp vụ

1. **Đơn vị tính.** Mọi số lượng trong `nvl` đều theo đơn vị chính. Hệ số quy đổi lấy theo thứ tự ưu tiên: chuẩn (g/kg, ml/lít) > trung vị tỷ lệ trên chứng từ > quy cách trong tên hàng. Ví dụ Sữa đặc 1 hộp = 913 ML, Rich 393, Cốt dừa 400.
2. **Hiệu lực công thức.** Với mỗi món × kho × ngày bán, chọn công thức có "Ngày áp dụng" lớn nhất mà vẫn ≤ ngày bán. Nếu trùng ngày: công thức riêng kho > đang hoạt động > cập nhật sau. Công thức đã tắt vẫn dùng cho giai đoạn trước đó.
3. **Phiên bản công thức.** Khi định lượng bị sửa tại chỗ trên iPOS, lần nạp sau sẽ mở phiên bản mới, hiệu lực từ "Ngày cập nhật". **Cần nạp file công thức hằng ngày** để giữ đủ lịch sử.
4. **Hàng bán thẳng.** Món trùng mã với hàng hoá và không có công thức thì trừ kho 1:1. Bán thành phẩm được bung tối đa 3 cấp.
5. **Giá vốn.** Bình quân gia quyền theo tháng, tính chung toàn chuỗi. Chỉ dùng số lượng và giá mua từ iPOS. Mặc định không gồm VAT. Dòng mua giá 0 không đưa vào bình quân. Không dùng giá trị tồn của iPOS: kiểm tra trên dữ liệu tháng 11, chỉ 8% giá tồn của iPOS nằm trong khoảng ×0,5–×2 so với giá mua thực tế, nhiều giá còn bị âm. Giá tồn đầu kỳ lấy theo thứ tự ở mục 1.
6. **Kiểm kê lấy từ XNT chi tiết.** iPOS ghi kết quả kiểm kê vào "Nhập/Xuất điều chỉnh" và tồn cuối kỳ, nên không có bảng kiểm kê nhập tay. Các cột tính của `fact_stock_period` tính theo kỳ của file XNT:
   - **Tiêu hao thực tế** = đầu kỳ + nhập (trừ điều chỉnh) − xuất không phải tiêu hao (chuyển đi, huỷ, khác, trả, chế biến/sơ chế) − cuối kỳ. Con số này bằng bán POS + bán hàng + phần hụt − phần dư.
   - **Chênh lệch** = tiêu hao thực tế − định mức (FABi × công thức).
   - **Chỉ có A06:** loại nhập/xuất lấy từ A03/A05, còn điều chỉnh = phần A06 lệch với chi tiết (`adjust_source = DERIVED`). Cách này đòi hỏi các file được xuất cùng lúc.
   - **Cùng kỳ × kho có cả hai file:** XNT chi tiết luôn được ưu tiên hơn A06, bất kể nạp file nào trước.
7. **Nạp lại an toàn.** File đã nạp rồi sẽ bị bỏ qua. `reprocess` và `month` chạy lại bao nhiêu lần cũng cho cùng kết quả.

## 4. Kết quả chạy thử với dữ liệu tháng 11

- **Thời gian:** nạp 6 file khoảng 17 giây, `build` khoảng 12 giây, `month` khoảng 12 giây.
- **Khớp với bản SQL trước:** tiêu hao 117.945 dòng OK + 7.231 dòng bán thẳng; so sánh với iPOS cùng 10.463 dòng, chênh lệch tuyệt đối 3,78 triệu; giá trị tồn 30/11 là 331 triệu; tồn cuối khớp A06 ở 3.112/3.278 dòng; điều chuyển 178 phiếu khớp, 6 phiếu chờ.
- **Lỗi đã phát hiện:** PEACH JASMINE YUZU từ 16/11 đến 20/11 ghi đường 1,7 KG/ly, nên iPOS trừ dư khoảng 154 kg. Ngoài ra có 185 NVL còn tồn nhưng chưa có giá và 4 NVL thiếu quy đổi.
- **XNT chi tiết (file xuất ngày 26/11):** đủ 7 kho, 3.278 dòng, tự cân đối 100%, đầu kỳ khớp A06 100%. Tháng 11 chưa có dòng điều chỉnh kiểm kê nào. Có 914 dòng lệch với A03/A05 vì XNT xuất muộn hơn (`XNT_VS_DETAIL`), nên cần xuất cùng lúc. Có 1.551 dòng tiêu hao theo kỳ có phát sinh; đẳng thức tiêu hao khớp ở tất cả.
- **Chạy trên đúng DDL `dwh` của bạn** (`tests/fixtures/dwh_ddl.sql`), bill giả lập từ A03. Tên cửa hàng FABi cố ý viết khác tên kho. Kết quả: 5 kho khớp theo tên, 1 kho ghép theo bill; không kho nào lệch với kết quả đối chiếu bill; kho tổng không ghép. Giá vốn: 121 NVL có giá mua, 3 NVL tính theo công thức. Với dữ liệu thử thêm một lần mua trước kỳ và một lần mua sau kỳ, giá tồn đầu kỳ lấy đúng LAST_PURCHASE và NEXT_PURCHASE.
- **Đã kiểm thử:** nạp A06 sau XNT chi tiết thì A06 bị bỏ qua; chỉ có A06 thì điều chỉnh được suy ra đúng ở 166 dòng lệch do xuất khác giờ; nạp trùng file bị bỏ qua; xử lý lại batch cho đúng số dòng cũ; công thức sửa tại chỗ tạo phiên bản 2 và từ thời điểm sửa thì tiêu hao dùng định lượng mới.

## 5. Việc cần làm trước khi chạy thật

Không có bước nhập tay nào. Chỉ cần:
1. **Nạp thêm 2–3 tháng file A11 trước tháng đầu tiên.** Khi đó 185 NVL còn `NO_COST_PRICE` sẽ tự có giá từ lần mua gần nhất. Những NVL vẫn không có giá thì vẫn tính được số lượng, chỉ thiếu giá trị.
2. Sau lần chạy đầu, xem `nvl.dim_warehouse`: cột `store_map_method` phải là NAME hoặc BILL cho cả 6 cửa hàng. Khi chạy, pipeline cũng in ra số kho chưa ghép.
3. 4 NVL chưa có quy đổi (SỮA TƯƠI HAPPY, Đà Lạt Yogurt Peach, NHÃN ĐÓNG HỘP, KEM CHANH LEO) sẽ tự có hệ số khi xuất hiện trên chứng từ, hoặc khi tên hàng có ghi quy cách. Trước đó, dòng công thức của chúng có `qty_base` = NULL.
4. **Mỗi kỳ kiểm kê:** sau khi chốt phiếu kiểm kê, xuất **cùng lúc** A03, A05, A11 và **XNT chi tiết (tất cả kho)**. Kỳ XNT phải kết thúc đúng thời điểm kiểm kê. File công thức xuất hằng ngày.

Thư mục `tests/` chứa script giả lập FABi DWH, chỉ dùng để chạy thử.

## 6. Giá vốn và tiền vốn lưu ở đâu

**Nguyên tắc:**
- Mọi giá vốn và tiền vốn trong `nvl` đều **do hệ thống tính**. Phương án hiện tại là `COST_METHOD = 'SYSTEM_WAVG'`: giá bình quân gia quyền theo tháng, tính từ giá mua trong A11.
- Giá vốn và tiền vốn của iPOS (`ivt_unit_cost`, `ivt_amount`, `open/in/out/close_amount`) **chỉ nằm ở `nvl_raw`**. Mọi dòng trong `nvl` có `batch_id` + `sheet_name` + `row_no` để truy về đúng dòng nvl_raw.

| Bảng | Giá vốn / 1 đơn vị chính | Tiền vốn |
|---|---|---|
| `fact_valuation` (**bảng giá gốc**) | `avg_unit_cost` | `open_value`, `purchase_value`, `close_value` |
| `fact_stock_movement` | `unit_cost` | `cost_amount`, `signed_cost_amount` |
| `fact_theoretical_usage` | `unit_cost` | `cost_amount` (giá vốn định mức theo dòng bán) |
| `fact_stock_period` | `unit_cost` | `open_value`, `close_value`, `waste_value`, `actual_usage_value`, `std_usage_value`, `variance_value`, `count_adjust_value` |
| `fact_stock_daily` | `unit_cost` | `open_value`, `close_value`, `waste_value` |
| `fact_transfer` | `unit_cost` | `out_value`, `diff_value` |

Mọi cột `unit_cost` đều lấy từ `fact_valuation.avg_unit_cost` của tháng tương ứng, và có cột `cost_method` ghi phương án đã dùng.

Lưu ý: `fact_purchase_line.unit_cost_excl_vat` / `unit_cost_incl_vat` là **giá mua**, tức là đầu vào để tính giá vốn, không phải giá vốn.

**Khi iPOS chính xác lại**, chỉ cần thêm phương án `'IPOS'` vào `COST_METHOD` (.env) và hàm `transform/costing.py::apply_costs`, rồi chạy lại `month`. Hàm đó sẽ đọc giá iPOS từ `nvl_raw` theo `batch_id` + `sheet_name` + `row_no`. Cấu trúc bảng không phải đổi.

## 7. Gợi ý cho AI agent tìm lỗi dữ liệu

Hệ thống không còn bảng lỗi. Dưới đây là các lỗi đã gặp với dữ liệu tháng 11 và nơi để tìm, dùng làm điểm xuất phát khi xây dựng agent:

| Lỗi | Cách phát hiện | Tháng 11 |
|---|---|---|
| File XNT xuất lệch thời điểm với A03/A05 | `fact_stock_period` (các cột theo loại) khác tổng `fact_stock_movement` cùng kỳ × kho × NVL | 914 dòng |
| Tồn âm | `fact_stock_period.close_qty < 0` | 328 |
| NVL còn tồn nhưng chưa có giá | `fact_valuation.cost_source = 'NO_PRICE'` và `close_qty > 0` | 185 |
| Phiếu chuyển kho chưa nhận / lệch số lượng | `fact_transfer.match_status <> 'MATCHED'` | 6 phiếu |
| iPOS trừ kho khác định mức (sai ĐVT trong công thức, công thức bị sửa) | `fact_stock_movement` (SALE_POS) so với `fact_theoretical_usage` theo ngày × kho × NVL | 43 (gồm lỗi 1,7 KG đường) |
| Bản công thức mới nhất đang tắt | `bom_validity.to_date IS NULL` và `bom_header.status <> 'Đang hoạt động'` | 33 |
| NVL trong công thức chưa quy đổi được | `bom_line.qty_base IS NULL` (phiên bản hiện hành) | 21 |
| Giá mua bất thường | `fact_purchase_line.pct_vs_month_avg` lớn | 19 dòng lệch > 50% |
| Phiếu huỷ số lượng bất thường | `fact_stock_movement` (WASTE) so với mức dùng hằng ngày, vd XH00001052 huỷ 18 KG Arabica | — |
| Kho chưa ghép cửa hàng FABi | `dim_warehouse.fabi_store_id IS NULL` và `type = 'store'` | 0 |
