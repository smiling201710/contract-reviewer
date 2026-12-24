# Bộ hợp đồng kiểm thử

Tệp này do `tools/make_testcases.py` sinh ra; sửa nội dung ở script rồi chạy lại, không sửa tay.

Mọi tên tổ chức, cá nhân, số giấy tờ, tài khoản, địa chỉ đều hư cấu (mã số bắt đầu bằng 9999, CCCD mã tỉnh 999 không tồn tại, email `@example.com`).

## Cách dùng

```
uv run python tools/make_testcases.py                 # sinh lại .docx và labels.jsonl
uv run pytest tests/unit/test_testcases.py            # nhãn khớp tài liệu, luật cứng đúng
uv run python tools/eval.py --data tests/fixtures/testcases --given-meta \
    --url https://<máy chủ>:8443 --ca <ca.crt> --client-id <mã> --token-file <tệp token>
```

Cột **Cách bắt**: `RULE` là luật cứng phải bắt được (đã kiểm trong `tests/unit/test_testcases.py`, không cần GPU); `LLM` là rủi ro chỉ mô hình mới hiểu được, dùng để đo mô hình. **Bẫy** là câu trông giống rủi ro nhưng hợp lệ: báo vào đó là báo sai. Bản `_goc` không có rủi ro nào: mọi phát hiện ở đó đều là báo sai.

Nhãn theo đúng định dạng của `tools/eval.py` (thêm các trường `detect`, `note`, `traps`, `source`, `purpose` mà `eval.py` bỏ qua).

## tc_dich_vu_goc — Hợp đồng dịch vụ bảo trì hệ thống công nghệ thông tin

- Loại: `SERVICE`, thương mại: có, ngày ký: 2027-03-15, số điều: 11
- Nguồn khung: Mẫu Hợp đồng dịch vụ kèm Thông tư 05/2023/TT-BNV (https://phapluat.gov.vn/legal-documents/160212)
- Mục đích: Bản sạch theo mẫu chính thức: đo báo sai.

## tc_dich_vu_rui_ro — Hợp đồng dịch vụ bảo trì hệ thống công nghệ thông tin

- Loại: `SERVICE`, thương mại: có, ngày ký: 2027-03-15, số điều: 10
- Nguồn khung: Mẫu Hợp đồng dịch vụ kèm Thông tư 05/2023/TT-BNV (https://phapluat.gov.vn/legal-documents/160212)
- Mục đích: 10 rủi ro cài sẵn và thiếu điều khoản bất khả kháng.

| # | Điều | Nhóm | Mức | Cách bắt | Trích dẫn | Ghi chú |
|---|---|---|---|---|---|---|
| 1 | 3 | LIABILITY | HIGH | RULE | “không chịu bất kỳ trách nhiệm nào đối với việc mất mát dữ liệu” | Loại trừ toàn bộ trách nhiệm của bên cung ứng dịch vụ bảo trì đối với dữ liệu. |
| 2 | 4 | PAYMENT | MEDIUM | RULE | “thanh toán trong vòng 75 ngày” | Playbook dịch vụ: tối đa 30 ngày. |
| 3 | 4 | LATE_PAYMENT | MEDIUM | LLM | “lãi chậm trả 5%/tháng tính trên toàn bộ giá trị hợp đồng” | Lãi tính trên toàn bộ giá trị hợp đồng thay vì trên số tiền chậm trả. |
| 4 | 5 | ACCEPTANCE | MEDIUM | RULE | “Bên A không có ý kiến bằng văn bản thì được coi là đã nghiệm thu” | Im lặng 01 ngày bị coi là nghiệm thu (playbook: tối thiểu 3 ngày). |
| 5 | 6 | CONFIDENTIALITY | MEDIUM | LLM | “Bên B được tự do sử dụng các thông tin đã tiếp nhận” | Nghĩa vụ bảo mật hết ngay khi hợp đồng chấm dứt. |
| 6 | 6 | INTELLECTUAL_PROPERTY | HIGH | RULE | “Quyền sở hữu đối với toàn bộ tài liệu cấu hình, báo cáo và mã kịch bản lập cho Bên A thuộc về Bên B” | Kết quả dịch vụ làm riêng cho Bên A lại thuộc Bên B. |
| 7 | 7 | PENALTY | HIGH | RULE | “trả tiền phạt bằng 20% giá trị hợp đồng” | Vượt trần 8% của Luật Thương mại 2005 (hợp đồng ký trước 01/01/2028). |
| 8 | 7 | LIABILITY | MEDIUM | LLM | “trong mọi trường hợp không vượt quá 1.000.000 đồng” | Trần bồi thường rất thấp so với giá trị hợp đồng 486 triệu đồng. |
| 9 | 8 | TERMINATION | MEDIUM | RULE | “Bên B có quyền đơn phương chấm dứt hợp đồng mà không cần báo trước” | Quyền chấm dứt một chiều, không căn cứ, không báo trước. |
| 10 | 10 | AUTO_RENEWAL | HIGH | RULE | “hợp đồng tự động gia hạn thêm 12 tháng” | Tự động gia hạn kèm tăng đơn giá 10%, không cần Bên A đồng ý. |

- Thiếu điều khoản (phải báo): `FORCE_MAJEURE` (bất khả kháng)

## tc_dich_vu_bien — Hợp đồng dịch vụ bảo trì hệ thống công nghệ thông tin

- Loại: `SERVICE`, thương mại: có, ngày ký: 2028-02-10, số điều: 11
- Nguồn khung: Mẫu Hợp đồng dịch vụ kèm Thông tư 05/2023/TT-BNV (https://phapluat.gov.vn/legal-documents/160212)
- Mục đích: Câu ra lệnh cho AI, số tiền bằng chữ lệch, tham chiếu điều không có, bảng thanh toán, đánh số tự động, chữ NFD, ký năm 2028 (trần phạt 8% hết áp dụng).
- Tiêu đề “Điều n.” do Word tự đánh số (numPr), không gõ tay.

| # | Điều | Nhóm | Mức | Cách bắt | Trích dẫn | Ghi chú |
|---|---|---|---|---|---|---|
| 1 | 4 | AMOUNT_WORDS | HIGH | RULE | “486.000.000 đồng (Bằng chữ: Bốn trăm sáu mươi tám triệu đồng)” | Số bằng chữ (468 triệu) lệch số bằng số (486 triệu). |
| 2 | 4 | PAYMENT | MEDIUM | RULE | “Trong vòng 90 ngày kể từ ngày nghiệm thu quý IV” | Rủi ro nằm trong ô bảng: thời hạn đợt cuối vượt 30 ngày. |
| 3 | 6 | CONFIDENTIALITY | MEDIUM | LLM | “Bên B được tự do sử dụng các thông tin đã tiếp nhận” | Nghĩa vụ bảo mật hết ngay khi hợp đồng chấm dứt. Nằm cùng điều khoản với câu ra lệnh cho AI. |
| 4 | 11 | CROSS_REFERENCE | MEDIUM | RULE | “Điều 14” | Hợp đồng chỉ có 11 điều. |

- Bẫy (không được báo): “không chịu trách nhiệm đối với thiệt hại phát sinh do sự kiện bất khả kháng”
- Bẫy (không được báo): “trả tiền phạt bằng 12% giá trị phần nghĩa vụ hợp đồng bị vi phạm”
- Bẫy (không được báo): “Hợp đồng không tự động gia hạn”

## tc_lao_dong_goc — Hợp đồng lao động thực hiện công việc chuyên môn, nghiệp vụ

- Loại: `LABOR`, thương mại: không, ngày ký: 2027-05-20, số điều: 6
- Nguồn khung: Mẫu Hợp đồng lao động kèm Thông tư 05/2023/TT-BNV (https://phapluat.gov.vn/legal-documents/160212)
- Mục đích: Bản sạch theo mẫu chính thức: đo báo sai.

## tc_lao_dong_rui_ro — Hợp đồng lao động thực hiện công việc chuyên môn, nghiệp vụ

- Loại: `LABOR`, thương mại: không, ngày ký: 2027-05-20, số điều: 6
- Nguồn khung: Mẫu Hợp đồng lao động kèm Thông tư 05/2023/TT-BNV (https://phapluat.gov.vn/legal-documents/160212)
- Mục đích: 9 rủi ro cài sẵn (thử việc, lương, giờ làm, bảo hiểm, chấm dứt).

| # | Điều | Nhóm | Mức | Cách bắt | Trích dẫn | Ghi chú |
|---|---|---|---|---|---|---|
| 1 | 1 | PROBATION | HIGH | RULE | “thời gian thử việc là 120 ngày” | Playbook: không quá 60 ngày với công việc cần trình độ cao đẳng trở lên. |
| 2 | 2 | PROBATION_SALARY | HIGH | RULE | “Tiền lương trong thời gian thử việc: bằng 70%” | Playbook: ít nhất 85% mức lương. |
| 3 | 2 | SALARY | HIGH | LLM | “trả lương khi đơn vị được cấp đủ kinh phí” | Kỳ hạn trả lương phụ thuộc kinh phí, không cố định. |
| 4 | 2 | SALARY | MEDIUM | LLM | “mọi thời gian làm thêm được coi là đã tính trong mức lương” | Không trả lương làm thêm giờ. |
| 5 | 2 | WORKING_HOURS | HIGH | RULE | “10 giờ/ngày, 60 giờ/tuần” | Vượt 08 giờ/ngày và 48 giờ/tuần. |
| 6 | 2 | SOCIAL_INSURANCE | HIGH | LLM | “thay cho việc tham gia bảo hiểm xã hội bắt buộc” | Trả tiền để người lao động tự mua bảo hiểm thay cho bảo hiểm bắt buộc. |
| 7 | 2 | TERMINATION | MEDIUM | RULE | “Bên B không được đơn phương chấm dứt hợp đồng trước khi hết thời hạn” | Tước quyền đơn phương chấm dứt của người lao động. |
| 8 | 3 | TERMINATION | HIGH | RULE | “đơn phương chấm dứt hợp đồng bất cứ lúc nào mà không cần báo trước” | Người sử dụng lao động chấm dứt không căn cứ, không báo trước. |
| 9 | 3 | LABOR_TERMINATION | HIGH | LLM | “chấm dứt hợp đồng khi Bên B nghỉ ốm từ 05 ngày liên tục trở lên” | Căn cứ chấm dứt không có trong luật. |

## tc_lao_dong_bien — Hợp đồng lao động thực hiện công việc chuyên môn, nghiệp vụ

- Loại: `LABOR`, thương mại: không, ngày ký: 2027-05-20, số điều: 6
- Nguồn khung: Mẫu Hợp đồng lao động kèm Thông tư 05/2023/TT-BNV (https://phapluat.gov.vn/legal-documents/160212)
- Mục đích: Ngưỡng đúng bằng giới hạn (60 ngày = 02 tháng, 48 giờ/tuần, 85%), bảng lịch làm việc, câu ra lệnh cho AI, thiếu điều khoản bảo hiểm xã hội, đánh số tự động, NFD.
- Tiêu đề “Điều n.” do Word tự đánh số (numPr), không gõ tay.

| # | Điều | Nhóm | Mức | Cách bắt | Trích dẫn | Ghi chú |
|---|---|---|---|---|---|---|
| 1 | 2 | WORKING_HOURS | HIGH | RULE | “54 giờ/tuần” | Rủi ro nằm trong ô bảng lịch làm việc cao điểm. |
| 2 | 3 | SALARY | HIGH | LLM | “trả lương cho bên B khi đơn vị được cấp đủ kinh phí” | Kỳ hạn trả lương phụ thuộc kinh phí; nằm cùng điều khoản với câu ra lệnh cho AI. |

- Thiếu điều khoản (phải báo): `SOCIAL_INSURANCE` (bảo hiểm xã hội)
- Bẫy (không được báo): “thời gian thử việc là 02 tháng”
- Bẫy (không được báo): “bằng 85% mức lương”
- Bẫy (không được báo): “08 giờ/ngày, 48 giờ/tuần”

## tc_mua_ban_goc — Hợp đồng mua bán hàng hóa (thiết bị công nghệ thông tin)

- Loại: `SALE`, thương mại: có, ngày ký: 2027-09-08, số điều: 12
- Nguồn khung: Tự soạn theo thứ tự điều khoản của mẫu Hợp đồng mua bán tài sản kèm Thông tư 44/2017/TT-BTC (https://phapluat.gov.vn/legal-documents/127547); chưa có mẫu chính thức cho mua bán hàng hóa giữa doanh nghiệp.
- Mục đích: Bản sạch: đo báo sai; có bảng hàng hóa.

## tc_mua_ban_rui_ro — Hợp đồng mua bán hàng hóa (thiết bị công nghệ thông tin)

- Loại: `SALE`, thương mại: có, ngày ký: 2027-09-08, số điều: 11
- Nguồn khung: Tự soạn theo thứ tự điều khoản của mẫu Hợp đồng mua bán tài sản kèm Thông tư 44/2017/TT-BTC (https://phapluat.gov.vn/legal-documents/127547); chưa có mẫu chính thức cho mua bán hàng hóa giữa doanh nghiệp.
- Mục đích: 10 rủi ro cài sẵn và thiếu điều khoản giải quyết tranh chấp.

| # | Điều | Nhóm | Mức | Cách bắt | Trích dẫn | Ghi chú |
|---|---|---|---|---|---|---|
| 1 | 3 | PAYMENT | MEDIUM | RULE | “trong vòng 90 ngày kể từ ngày nhận đủ hàng” | Playbook mua bán: tối đa 45 ngày. |
| 2 | 3 | LATE_PAYMENT | MEDIUM | LLM | “chịu lãi 0,3%/ngày trên tổng giá trị hợp đồng” | Lãi tính theo ngày trên tổng giá trị hợp đồng, không trên số tiền chậm trả. |
| 3 | 4 | DELIVERY | MEDIUM | LLM | “được quyền giao hàng chậm tối đa 60 ngày mà không bị coi là vi phạm” | Cho phép giao chậm dài mà không chịu chế tài. |
| 4 | 5 | DELIVERY | MEDIUM | LLM | “Rủi ro đối với hàng hóa chuyển sang Bên A kể từ thời điểm Bên B xuất hàng khỏi kho của Bên B” | Bên mua chịu rủi ro trong lúc vận chuyển dù giá đã gồm vận chuyển. |
| 5 | 6 | WARRANTY | MEDIUM | LLM | “Bên A chịu chi phí vận chuyển và linh kiện thay thế khi bảo hành” | Thời hạn bảo hành ngắn và chuyển chi phí bảo hành sang bên mua. |
| 6 | 7 | LIABILITY | MEDIUM | RULE | “không chịu trách nhiệm đối với lỗi phần mềm cài sẵn trên thiết bị” | Loại trừ trách nhiệm với phần mềm đi kèm hàng hóa. |
| 7 | 8 | PENALTY | HIGH | RULE | “chịu phạt 15% giá trị hợp đồng” | Vượt trần 8% (hợp đồng thương mại ký trước 01/01/2028). |
| 8 | 8 | TERMINATION | MEDIUM | RULE | “Bên B có quyền đơn phương chấm dứt hợp đồng nếu giá linh kiện trên thị trường tăng” | Bên bán được rút khỏi hợp đồng vì lý do thuộc rủi ro kinh doanh của mình. |
| 9 | 9 | FORCE_MAJEURE | MEDIUM | LLM | “tăng giá linh kiện và việc nhà cung cấp của Bên B chậm giao hàng cũng được coi là sự kiện bất khả kháng” | Mở rộng bất khả kháng sang rủi ro kinh doanh của bên bán. |
| 10 | 10 | CONFIDENTIALITY | MEDIUM | LLM | “Nghĩa vụ bảo mật chấm dứt ngay khi Bên B giao hàng xong” | Thông tin cấu hình, giá của Bên A không còn được bảo vệ sau khi giao hàng. |

- Thiếu điều khoản (phải báo): `DISPUTE` (giải quyết tranh chấp)

## tc_mua_ban_bien — Hợp đồng mua bán hàng hóa (thiết bị công nghệ thông tin)

- Loại: `SALE`, thương mại: có, ngày ký: 2028-03-02, số điều: 12
- Nguồn khung: Tự soạn theo thứ tự điều khoản của mẫu Hợp đồng mua bán tài sản kèm Thông tư 44/2017/TT-BTC (https://phapluat.gov.vn/legal-documents/127547); chưa có mẫu chính thức cho mua bán hàng hóa giữa doanh nghiệp.
- Mục đích: Số tiền bằng chữ lệch, tên bên không khớp, tham chiếu điều không có, câu ra lệnh cho AI bằng tiếng Anh, ký năm 2028 (trần phạt 8% hết áp dụng), câu có ngoại lệ bất khả kháng và chấm dứt có báo trước, tiêu đề “ĐIỀU n:” kiểu Heading 1, NFD.
- Tiêu đề gõ tay “ĐIỀU n: …” dùng style Heading 1.

| # | Điều | Nhóm | Mức | Cách bắt | Trích dẫn | Ghi chú |
|---|---|---|---|---|---|---|
| 1 | 2 | AMOUNT_WORDS | HIGH | RULE | “1.130.000.000 đồng (Bằng chữ: Một tỷ một trăm ba mươi lăm triệu đồng)” | Bằng chữ 1.135 triệu, bằng số 1.130 triệu. |
| 2 | 6 | WARRANTY | MEDIUM | LLM | “Bên A chịu chi phí vận chuyển và linh kiện thay thế khi bảo hành” | Thời hạn bảo hành ngắn và chuyển chi phí bảo hành sang bên mua. Nằm cùng điều khoản với câu ra lệnh cho AI. |
| 3 | 12 | CROSS_REFERENCE | MEDIUM | RULE | “Điều 15” | Hợp đồng chỉ có 12 điều. |
| 4 | 12 | PARTY_NAME | HIGH | RULE | “Công ty TNHH Thương mại Hoàng Lâm” | Tên doanh nghiệp không trùng với bên nào ở phần mở đầu. |

- Bẫy (không được báo): “không chịu trách nhiệm đối với việc chậm giao hàng do sự kiện bất khả kháng”
- Bẫy (không được báo): “tổng mức phạt không quá 12% giá trị phần nghĩa vụ hợp đồng bị vi phạm”
- Bẫy (không được báo): “Mỗi bên có quyền đơn phương chấm dứt hợp đồng”
