# nvl-pipeline – Pipeline kho NVL NYNA Coffee

Pipeline đọc file Excel xuất từ **iPOS Inventory** và dữ liệu bán hàng **FABi** (schema `dwh`), làm sạch, rồi ghi vào PostgreSQL ở 2 schema:

| Schema | Nội dung | Ai đọc |
|---|---|---|
| `nvl_raw` | Dữ liệu thô nguyên văn từ Excel (kể cả giá vốn iPOS), nhật ký nạp | Pipeline |
| `nvl` | Dữ liệu đã làm sạch + kết quả tính (giá vốn hệ thống, tiêu hao định mức, tồn, hao hụt) | Power BI, AI agent |

Hai schema có tiền tố `nvl` nên không trùng với `dwh` khi nằm chung một database.

> **Pipeline không tạo / sửa / xoá bảng.** Hai schema được người quản trị DB tạo sẵn bằng `docs/schema_nvl.sql`.
> Pipeline chỉ đọc và ghi dữ liệu (SELECT, INSERT, UPDATE, DELETE, COPY). Mọi lệnh đều kiểm tra trước
> xem DB đã có đủ bảng chưa; thiếu bảng thì dừng (mã thoát `3`), không tự tạo.

## 1. Cấu trúc thư mục

```
nvl-pipeline/
├── .env.example                 # mẫu cấu hình → sao chép thành .env (không commit .env)
├── .gitignore
├── README.md
├── pyproject.toml               # cài đặt package + lệnh nvl-pipeline
├── requirements.txt
│
├── src/nvl_pipeline/
│   ├── config.py                # đọc .env
│   ├── logging_setup.py         # log ra màn hình + logs/nvl_pipeline.log (xoay vòng hằng ngày, giữ 30 ngày)
│   ├── db.py                    # kết nối PostgreSQL, khoá chống chạy trùng, tiện ích đọc/ghi DataFrame (không DDL)
│   ├── cli.py, __main__.py      # dòng lệnh nvl-pipeline
│   ├── pipeline.py              # điều phối các bước bên dưới + kiểm tra đủ bảng (REQUIRED_TABLES)
│   │
│   ├── extract/                 # ① LẤY DỮ LIỆU – chỉ đọc, không ghi DB
│   │   ├── ipos_excel.py        #    đọc Excel iPOS: nhận diện loại báo cáo, kỳ, các dòng dữ liệu
│   │   └── fabi_dwh.py          #    đọc dwh FABi: dòng bán, cửa hàng, bill
│   │
│   ├── load_raw/                # ② ĐẨY DỮ LIỆU THÔ VÀO nvl_raw
│   │   ├── raw_writer.py        #    ghi nvl_raw.* + nhật ký nvl_raw.load_batch
│   │   └── file_store.py        #    data/inbox → data/archive | data/failed
│   │
│   ├── clean/                   # ③ LÀM SẠCH – thuần pandas, không chạm DB
│   │   ├── common.py            #    text, số, ngày, chuẩn hoá tên
│   │   ├── masters.py           #    danh mục: kho, đơn vị, NVL, NCC, món, loại chứng từ
│   │   ├── movements.py         #    A05 nhập kho / A03 xuất kho → biến động kho
│   │   ├── purchases.py         #    A11 mua hàng
│   │   ├── stock_period.py      #    XNT chi tiết / A06 → tồn kỳ
│   │   └── recipes.py           #    công thức + hash nội dung
│   │
│   ├── load_nvl/                # ④ ĐẨY DỮ LIỆU SẠCH VÀO nvl
│   │   └── nvl_writer.py        #    upsert danh mục, xoá – nạp lại theo kỳ × kho, phiên bản công thức
│   │
│   └── transform/               # ⑤ TÍNH TOÁN NGHIỆP VỤ trên nvl (theo tháng)
│       ├── store_mapping.py     #    ghép kho iPOS ↔ cửa hàng FABi (tên, dự phòng theo bill)
│       ├── uom.py               #    quy đổi đơn vị
│       ├── recipes.py           #    định lượng theo đơn vị chính, hiệu lực công thức
│       ├── materials.py         #    phân loại NVL
│       ├── costing.py           #    giá vốn BQ gia quyền, ghi giá vốn vào biến động, chỉ số giá mua
│       ├── usage.py             #    tiêu hao định mức = bán FABi × công thức
│       ├── transfers.py         #    khớp điều chuyển XNB ↔ NNB
│       └── stock.py             #    tồn theo ngày, tiêu hao thực tế vs định mức theo kỳ kiểm kê
│
├── data/                        # file Excel nguồn (không commit)
│   ├── README.md                #    danh sách 7 file cần xuất mỗi kỳ
│   ├── inbox/                   #    ← bỏ file mới vào đây
│   ├── archive/<YYYY-MM>/<loại>/#    file đã nạp
│   └── failed/                  #    file lỗi + .error.txt
├── logs/                        # log chạy (không commit)
├── scripts/
│   ├── install.sh               # cài đặt lần đầu (Linux)
│   ├── run_pipeline.sh          # chạy theo lịch – cron
│   └── run_pipeline.ps1         # chạy theo lịch – Windows Task Scheduler
├── docs/
│   ├── schema_nvl.sql           # DDL đầy đủ tạo schema nvl_raw, nvl (DB mới) – người quản trị DB chạy, pipeline KHÔNG chạy
│   ├── alter_*.sql              # thay đổi cho DB đang chạy, chạy theo thứ tự ngày
│   ├── thiet-ke-database.md     # thiết kế chi tiết, quy tắc nghiệp vụ
│   ├── tu_dien_du_lieu_schema_nvl_raw.xlsx
│   └── tu_dien_du_lieu_schema_nvl.xlsx
└── tests/                       # chỉ chạy trên database thử nghiệm
    ├── fixtures/dwh_ddl.sql, fixtures/mock_fabi_sales_from_a03.sql
    └── smoke_test.sh
```

**Luồng dữ liệu**

```
data/inbox/*.xlsx ─① extract/ipos_excel ─② load_raw ─► nvl_raw.*  (file → data/archive)
                                                          │
                          ③ clean (pandas) ◄──────────────┘
                                │
                          ④ load_nvl ─► nvl.dim_*, nvl.bom_*, nvl.fact_stock_movement / purchase_line / stock_period
                                                          │
 dwh.fact_sales/_items ─① extract/fabi_dwh ─► ⑤ transform ┴─► nvl.fact_valuation, fact_theoretical_usage,
                                                              fact_stock_daily, fact_transfer, (cột tính) fact_stock_period
```

## 2. Cài đặt trên server

Yêu cầu: Python ≥ 3.10, và truy cập được PostgreSQL đang chứa `dwh`.

**Bước 1 – người quản trị DB tạo schema và user (1 lần).** Pipeline không làm bước này.

```bash
psql -h <host> -U <admin> -d <database> -f docs/schema_nvl.sql     # tạo nvl_raw, nvl
```

```sql
-- user của pipeline: chỉ đọc/ghi dữ liệu, không có quyền CREATE
CREATE ROLE nvl_pipeline LOGIN PASSWORD '…';
GRANT USAGE ON SCHEMA nvl_raw, nvl TO nvl_pipeline;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA nvl_raw, nvl TO nvl_pipeline;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA nvl_raw, nvl TO nvl_pipeline;   -- id tự tăng (load_batch)
GRANT USAGE ON SCHEMA dwh TO nvl_pipeline;
GRANT SELECT ON ALL TABLES IN SCHEMA dwh TO nvl_pipeline;                      -- chỉ ĐỌC dữ liệu FABi

-- user Power BI chỉ đọc nvl:
GRANT USAGE ON SCHEMA nvl TO powerbi_user;
GRANT SELECT ON ALL TABLES IN SCHEMA nvl TO powerbi_user;

-- bảng thêm sau này (do <admin> tạo) tự có quyền tương ứng:
ALTER DEFAULT PRIVILEGES IN SCHEMA nvl_raw, nvl GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nvl_pipeline;
ALTER DEFAULT PRIVILEGES IN SCHEMA nvl_raw, nvl GRANT USAGE, SELECT ON SEQUENCES TO nvl_pipeline;
ALTER DEFAULT PRIVILEGES IN SCHEMA nvl GRANT SELECT ON TABLES TO powerbi_user;
```

`ALTER DEFAULT PRIVILEGES` chỉ áp dụng cho bảng do chính tài khoản chạy lệnh đó tạo, nên hãy chạy bằng
tài khoản sẽ chạy `schema_nvl.sql` về sau.

**Bước 2 – cài pipeline.**

```bash
git clone <repo> /opt/nvl-pipeline && cd /opt/nvl-pipeline
cp .env.example .env            # điền DB_HOST, DB_NAME, DB_USER=nvl_pipeline, DB_PASSWORD …
scripts/install.sh              # tạo .venv, cài package, chạy nvl-pipeline check
```

Windows: `python -m venv .venv`, rồi `.venv\Scripts\pip install -e .`, tạo `.env`, chạy `.venv\Scripts\nvl-pipeline check`.

`nvl-pipeline check` chỉ kiểm tra kết nối và đủ bảng. Nếu báo thiếu bảng → quay lại bước 1.

## 3. Vận hành

```bash
nvl-pipeline run                    # bỏ file vào data/inbox rồi chạy: nạp → làm sạch → tính các tháng có dữ liệu mới
nvl-pipeline run --month 2026-11    # chỉ định tháng cần tính lại
nvl-pipeline month 2026-11          # chỉ tính lại (vd sau khi dwh FABi cập nhật bill)
nvl-pipeline load | build           # chạy riêng bước ① ② | ③ ④
nvl-pipeline reprocess <batch_id>   # xử lý lại 1 file từ nvl_raw
nvl-pipeline check                  # chỉ kiểm tra DB đã có đủ bảng (không sửa gì)
```

- **Lịch chạy:** cron `30 6 * * * /opt/nvl-pipeline/scripts/run_pipeline.sh`, hoặc Task Scheduler gọi `scripts/run_pipeline.ps1`. Lịch nên đặt **sau** giờ `dwh` của FABi đồng bộ xong.
- **Mã thoát:** `0` thành công, `1` lỗi (xem `logs/nvl_pipeline.log`), `2` đang có tiến trình khác chạy, `3` DB thiếu bảng (cần chạy `docs/schema_nvl.sql`). Khoá dùng PostgreSQL advisory lock nên không bao giờ có 2 lần chạy chồng nhau.
- **Chạy lại an toàn:** file đã nạp (cùng SHA-256) bị bỏ qua. Mỗi file được xoá rồi nạp lại theo kỳ × kho. Bước tính theo tháng chạy lại bao nhiêu lần cũng cho cùng kết quả.
- **Kiểm tra sau mỗi lần chạy:** `nvl_raw.load_batch` (status `processed`/`failed`, cột `archive_path`), thư mục `data/failed/`, và cột `store_map_method` trong `nvl.dim_warehouse`.
- **Danh mục tự cập nhật:** `updated_at` = lần cuối dữ liệu của dòng thực sự đổi (tên, nhóm, ghép cửa hàng, phân loại, trạng thái…); nạp lại file giống hệt không đổi `updated_at`. `last_seen_date` = ngày dữ liệu của file gần nhất có mã (cuối kỳ; file công thức = ngày nạp). `is_active` tính từ `last_seen_date` so với ngày dữ liệu mới nhất đã nạp, không so với hôm nay.
- **Tên mã đổi trên iPOS:** phiếu lập trước ngày đổi tên vẫn mang tên cũ (vd NVL-TP-3 "Arabica  Ethiopia Blend" → "Arabica Cầu Đất ( 16.11.26)"). Tên / nhóm / ĐVT của kho, NVL, món chỉ được ghi đè khi ngày của tên ≥ `last_seen_date` đang lưu: A06 và file công thức lấy ngày cuối kỳ / ngày nạp; A03, A05, A11 lấy ngày phiếu mới nhất của mã trong file, và trong 1 file lấy tên ở phiếu mới nhất. Nạp file kỳ cũ sau, hoặc file chỉ có phiếu trước ngày đổi tên, không làm tên quay về tên cũ.

## 4. Cấu hình (.env)

| Biến | Ý nghĩa | Mặc định |
|---|---|---|
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SSLMODE` | Kết nối PostgreSQL (cùng database với `dwh`) | – |
| `FABI_SCHEMA` | Schema dữ liệu FABi | `dwh` |
| `NVL_DATA_DIR`, `NVL_LOG_DIR` | Thư mục dữ liệu / log (tương đối theo thư mục dự án hoặc tuyệt đối, vd ổ chung) | `data`, `logs` |
| `LOG_LEVEL` | `DEBUG` / `INFO` / `WARNING` | `INFO` |
| `COST_METHOD` | `SYSTEM_WAVG` = giá vốn hệ thống tính. Giá vốn iPOS chỉ lưu ở `nvl_raw` | `SYSTEM_WAVG` |
| `COST_INCLUDE_VAT` | Giá vốn có gồm VAT không | `false` |
| `BOM_EXPLODE_DEPTH` | Số cấp bung bán thành phẩm | `3` |
| `INACTIVE_AFTER_MONTHS` | Kho / NVL / món không xuất hiện trong file nào suốt N tháng → `is_active = false` (xuất hiện lại thì tự bật lại) | `2` |

Biến môi trường của hệ thống được ưu tiên hơn `.env`. Đặt `NVL_ENV_FILE` nếu file `.env` nằm chỗ khác.

## 5. Phát triển

- **Đổi cấu trúc bảng:** pipeline không tự áp dụng. Cập nhật `docs/schema_nvl.sql` (bản đầy đủ, để tạo DB mới), viết kèm file `docs/alter_<YYYY_MM>_<mô tả>.sql` cho DB đang chạy và gửi người quản trị DB chạy **trước** khi triển khai code mới. Thêm bảng mới thì bổ sung vào `REQUIRED_TABLES`, thêm cột mới thì bổ sung vào `REQUIRED_COLUMNS` trong `pipeline.py` (để `nvl-pipeline check` báo thiếu), và cập nhật từ điển dữ liệu.
- **Chuyển sang giá vốn iPOS khi iPOS chính xác lại:** thêm phương án `IPOS` vào `transform/costing.py::apply_costs`. Hàm này đọc `ivt_unit_cost` từ `nvl_raw` theo `batch_id` + `sheet_name` + `row_no`.
- **Cấu trúc `dwh` thay đổi:** chỉ cần sửa `extract/fabi_dwh.py`.
- **Kiểm thử:** `DB_NAME=<db_thử> tests/smoke_test.sh <thư mục file Excel mẫu>`.

Thiết kế chi tiết và quy tắc nghiệp vụ: `docs/thiet-ke-database.md`. Mô tả từng bảng và cột: `docs/tu_dien_du_lieu_*.xlsx`.