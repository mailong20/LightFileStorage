# LightFileStorage V0.5 — CLINIC Integration Guide

**29/12/2026 | Local testing | API v1**

Căn cứ: main.py, security.py, ClinicDtos.cs và README.md trong LightFileStorage V0.5. Giao diện UI Redesign không thay đổi contract. Tài liệu dành cho C# 7.3, .NET Framework 4.7.2, WinForms và WebView2. Chỉ dùng dữ liệu giả; chưa nghiệm thu Production.

## 1. Kết nối và xác thực

- Base URL: `http://127.0.0.1:8000/api/v1` (chỉ cùng máy chạy service).
- Swagger: `http://127.0.0.1:8000/docs`; OpenAPI: `/openapi.json` tại root.
- Header mọi request nghiệp vụ: `X-API-Key: <KEY>`; health không yêu cầu key.
- Admin cấp key CLINIC với `file.read`, `file.upload`, `file.update`, `file.delete`. Các quyền restore, verify, list chưa cấp; gọi sẽ nhận 403. Key hết hạn theo UTC; không tự động gia hạn. IP/CIDR để trống khi test Local.
- Giữ key ở C# Native, không đưa vào Angular, URL, log, Git hoặc SQL dạng plaintext. Dùng DPAPI hoặc kho bí mật phù hợp. Không dùng cookie Admin trong client. Production phải có HTTPS, VPN và kiểm thử bảo mật.

Cấu hình đề xuất (không phải cấu hình đã có trong CLINIC):
```json
{"FileStorage":{"BaseUrl":"http://127.0.0.1:8000/api/v1/","TimeoutSeconds":60}}
```

## 2. API contract

Mọi đường dẫn dưới đây tương đối với `/api/v1`. JSON dùng camelCase. Các API thành công trả HTTP 200 trừ upload trả 201. Download/preview trả binary, HEAD không có body.

| Method | Endpoint | Request | Response / quyền |
|---|---|---|---|
| GET | /health | Không | 200; status, version; public |
| POST | /files/upload | multipart: file | 201; FileDto; upload |
| POST | /files/upload-batch | multipart: files lặp lại | 201; List<FileDto>; upload |
| GET | /files/{id} | Không | FileDto; read |
| HEAD | /files/{id} | Không | 200 hoặc 404; read |
| GET | /files/{id}/download | Không | Binary; read |
| GET | /files/{id}/preview | Không | Binary ảnh; read |
| PUT | /files/{id} | multipart: file, expectedVersion, updatedBy?, reason? | FileDto; update |
| PATCH | /files/{id}/metadata | JSON: originalName, expectedVersion, updatedBy? | FileDto; update |
| GET | /files/{id}/versions | Không | List<FileDto>; read |
| GET | /files/{id}/versions/{version}/download | Không | Binary; read |
| POST | /files/{id}/versions/{version}/restore | JSON: expectedVersion, updatedBy?, reason? | FileDto; restore |
| DELETE | /files/{id} | Không | DeleteDto; delete |
| POST | /files/{id}/verify | Không | VerifyDto; verify |

`?` là tùy chọn. Quyền trong bảng có tiền tố `file.`. API list dành cho quản trị/được cấp quyền riêng, không cần cho luồng CLINIC.

## 3. Response và DTO

Thành công: `{"success":true,"data":...}`. Lỗi: `{"success":false,"error":{"code":"FILE_NOT_FOUND","message":"File not found"}}`. Trường data/error có thể không xuất hiện; không giả định luôn có null. Health data: `{"status":"ok","version":"0.5.0"}`.

| FileDto JSON | Kiểu C# | Ý nghĩa |
|---|---|---|
| fileId | string | ID bất biến yyyyMMdd_UUID |
| relativePath | string | Đường dẫn logic bất biến |
| originalName | string | Tên hiển thị hiện tại |
| contentType | string | MIME |
| size | long | Byte |
| sha256 | string | SHA256 hex nội dung phiên bản |
| createdAt | DateTimeOffset | UTC |
| category | string | images hoặc documents |
| downloadUrl | string | Đường dẫn từ root, gồm /api/v1 |
| previewUrl | string | Đường dẫn từ root; null với PDF/DOCX/REPX |
| deleted | bool | Đã xóa mềm |
| version | int | Bắt đầu 1 |
| updatedAt | DateTimeOffset? | Có thể vắng ở bản đầu |
| updatedBy | string | Có thể null/vắng; do client khai báo |
| reason | string | Có thể null/vắng |

DTO đầy đủ trong ClinicDtos.cs đi kèm. DeleteDto: fileId, deleted. VerifyDto: fileId, valid, sha256. Verify có thể trả success=true nhưng valid=false; phải kiểm tra cả hai.

## 4. Ví dụ gọi API

PowerShell (thay key và đường dẫn file):
```powershell
$base = 'http://127.0.0.1:8000/api/v1'
$key = '<KEY>'
curl.exe -H "X-API-Key: $key" -F "file=@C:\Temp\test.png" "$base/files/upload"
curl.exe -H "X-API-Key: $key" -F "files=@C:\Temp\test.png" -F "files=@C:\Temp\test2.png" "$base/files/upload-batch"
$id = '<fileId trả về>'
curl.exe -H "X-API-Key: $key" "$base/files/$id"
curl.exe -H "X-API-Key: $key" "$base/files/$id/download" -o C:\Temp\download.png
curl.exe -X PUT -H "X-API-Key: $key" -F "file=@C:\Temp\test2.png" -F "expectedVersion=1" "$base/files/$id"
```

Đổi tên: PATCH `/files/{id}/metadata`, Content-Type application/json, body `{"originalName":"AnhMoi.png","expectedVersion":2,"updatedBy":"USER01"}`. Khôi phục phiên bản: POST `/files/{id}/versions/1/restore`, body `{"expectedVersion":3,"reason":"Restore"}` (cần quyền restore). Các số version chỉ minh họa, luôn lấy version thực tế trước khi sửa.

C# mẫu upload (Newtonsoft.Json, System.Net.Http; dùng HttpClient tái sử dụng, BaseAddress kết thúc bằng /):
```csharp
using (var form = new MultipartFormDataContent())
using (var stream = File.OpenRead(path))
{
    form.Add(new StreamContent(stream), "file", Path.GetFileName(path));
    using (var req = new HttpRequestMessage(HttpMethod.Post, "files/upload"))
    {
        req.Headers.Add("X-API-Key", apiKey);
        req.Content = form;
        using (var res = await http.SendAsync(req, cancellationToken))
        {
            var json = await res.Content.ReadAsStringAsync();
            var result = JsonConvert.DeserializeObject<ApiResponse<FileDto>>(json);
            // Kiểm tra HTTP status, result.Success, Data và Error trước khi lưu DB.
        }
    }
}
```
Download dùng HttpCompletionOption.ResponseHeadersRead và CopyToAsync vào file tạm; kiểm tra status trước khi đọc binary. URL trả về bắt đầu /api/v1 nên resolve từ origin, không nối thêm /api/v1 lần nữa. Chỉ gửi key tới origin đã cấu hình; không tự động theo redirect sang host khác.

## 5. Mã lỗi thực tế

| HTTP | Code | Xử lý phía CLINIC |
|---|---|---|
| 400 | INVALID_REQUEST | Kiểm tra field/JSON |
| 400 | INVALID_FILE_ID | Kiểm tra ID |
| 400 | BATCH_FILE_LIMIT_EXCEEDED | Chia batch tối đa 5 |
| 401 | INVALID_API_KEY | Kiểm tra cấu hình key |
| 401 | API_KEY_DISABLED | Liên hệ Admin |
| 401 | API_KEY_EXPIRED | Cấp key mới/gia hạn |
| 401 | API_KEY_REVOKED | Cấp key mới |
| 403 | PERMISSION_DENIED | Kiểm tra quyền |
| 403 | IP_NOT_ALLOWED | Kiểm tra IP/CIDR |
| 404 | FILE_NOT_FOUND | File không tồn tại hoặc đã xóa |
| 404 | VERSION_NOT_FOUND | Làm mới lịch sử |
| 409 | VERSION_CONFLICT | Đọc lại metadata, hỏi người dùng trước khi sửa lại |
| 409 | FILE_DELETED | Không cho sửa file đã xóa |
| 413 | FILE_TOO_LARGE | File vượt 20 MiB |
| 413 | BATCH_TOO_LARGE | Batch vượt 50 MiB hoặc body vượt giới hạn |
| 415 | UNSUPPORTED_FILE_TYPE | Định dạng/preview không hỗ trợ |
| 415 | FILE_TYPE_MISMATCH | Không đổi MIME khi update |
| 422 | INVALID_FILE_CONTENT | File rỗng/hỏng/sai định dạng |
| 429 | UPLOAD_LIMIT_REACHED | Chờ Retry-After |
| 429 | CLIENT_UPLOAD_LIMIT_REACHED | Chờ hàng đợi client |
| 429 | DOWNLOAD_LIMIT_REACHED | Chờ Retry-After |
| 500 | STORAGE_INCONSISTENT | Báo quản trị, không tự xóa liên kết |
| 500 | INTERNAL_ERROR | Báo lỗi hệ thống |
| 507 | INSUFFICIENT_STORAGE | Báo ổ đĩa thiếu dung lượng |
| Khác | HTTP_ERROR | Xử lý HTTP chung |

429 hiện trả Retry-After: 2 giây. HEAD chỉ đọc status. Xử lý thêm timeout, mất mạng, JSON lỗi hoặc response proxy không phải JSON. Không tự retry upload sau timeout không rõ kết quả: server chưa có idempotency key, có thể sinh file trùng. Không giả định FILE_LOCKED hay FILE_UPDATE_FAILED đã triển khai.

## 6. Giới hạn D18 và lưu trữ

20 MiB/file (20.971.520 byte); 50 MiB/batch (52.428.800 byte); 5 file/batch; 2 upload toàn server; 1 upload mỗi IP client; 5 download/preview toàn server. PUT và restore dùng upload slot. Chunk 256 KiB; dự trữ ổ đĩa 2 GiB; ảnh tối đa 25 triệu pixel. Body upload có thêm 1 MiB overhead. Một process. Client queue tuần tự, không block UI; các máy chung IP có thể dùng chung giới hạn.

Định dạng: PNG, JPG/JPEG, BMP, WebP, PDF, DOCX, REPX. PDF chỉ kiểm tra chữ ký, không preview; DOCM/Excel/DICOM/video chưa hỗ trợ. Không nén hoặc giảm chất lượng ảnh. Lưu theo ngày UTC, UUID, metadata JSON; không truy cập trực tiếp đường dẫn vật lý. Version tăng khi PUT, PATCH và restore; giữ ID/path; đổi tên cũng sao chép payload. DELETE xóa mềm, không có API khôi phục file đã xóa.

## 7. Yêu cầu triển khai CLINIC (đề xuất)

1. Khảo sát D:\CLINIC, luồng upload/chụp ảnh hiện có, bảng lưu liên kết, Native Bridge và quyền nghiệp vụ. Không tự sửa schema trước khi Owner duyệt.
2. Tạo FileStorageClient dùng HttpClient tái sử dụng, async/cancellation, DTO chung, hàng đợi upload, mapping lỗi tiếng Việt; không đưa key xuống WebView2.
3. Upload ảnh tạm; chỉ lưu liên kết FileId, RelativePath và metadata cần thiết sau khi server xác nhận. Nếu lưu DB thất bại, giữ thông tin file để đối soát; không tự xóa dữ liệu. Giữ ảnh tạm tới khi cả hai bước thành công.
4. Khi mở ảnh/in phiếu, gọi download/preview; C# truyền dữ liệu an toàn qua cơ chế Native Bridge phù hợp. Không dùng Base64 cho file lớn nếu có phương án stream/file tạm an toàn. Xóa cache tạm theo chính sách.
5. Update: lấy version hiện tại, PUT cùng MIME, lưu version mới nếu cần; xử lý 409. Phiếu đã hoàn thành phải tuân thủ quyền và quy tắc revision CLINIC, không dùng API file để vượt nghiệp vụ. Xóa mềm chỉ sau kiểm tra liên kết/quyền; tránh xóa file dùng chung.
6. Ghi DEV_STATUS.md, DEV_LOG.md, báo cáo mapping và test; không thay đổi luồng cũ ngoài phạm vi được duyệt.

## 8. Checklist nghiệm thu Local

| ID | Test | Kỳ vọng |
|---|---|---|
| T01 | Health, key đúng/sai/hết hạn | 200/401 phù hợp |
| T02 | Upload ảnh và batch | 201, DTO đầy đủ |
| T03 | Download/preview và SHA256 client | Byte đúng file gốc |
| T04 | PUT và tải phiên bản cũ | ID giữ nguyên, version tăng |
| T05 | expectedVersion cũ | 409, không mất nội dung |
| T06 | Đổi tên | Version tăng, nội dung giữ nguyên |
| T07 | Xóa mềm, HEAD/GET | 200 rồi 404 |
| T08 | File quá lớn, batch 6 file, file giả | 413/400/422 |
| T09 | Hai upload cùng IP, tải đồng thời | 429 đúng giới hạn |
| T10 | Restore/verify/list bằng key hiện tại | 403 |
| T11 | Mất mạng, timeout, DB lưu thất bại | Không mất ảnh tạm, không retry mù |
| T12 | Khởi động lại service, mở lại ảnh/in phiếu | Liên kết vẫn đọc được |

Tất cả test tích hợp CLINIC: NOT_RUN. Chưa kiểm tra source CLINIC, Windows thực tế, concurrency, crash recovery, hiệu năng VPS. API Key không phân vùng theo bệnh nhân/ứng dụng: quyền file có phạm vi toàn kho. Chưa có backup/archive, chống mã độc đầy đủ, idempotency hoặc HTTPS Production. Không dùng bệnh án thật cho tới khi các rủi ro được xử lý và nghiệm thu.

## 9. V0.5 — Mẫu in UI6 DOCX/REPX

| Extension | MIME trả về | Category | Preview |
|---|---|---|---|
| .docx | application/vnd.openxmlformats-officedocument.wordprocessingml.document | documents | Không |
| .repx | application/xml | documents | Không |

Gửi multipart field file / files như trước; MIME chuẩn hoặc application/octet-stream. DOCX chấp nhận application/zip, application/x-zip-compressed; REPX chấp nhận text/xml. MIME sai trả INVALID_FILE_CONTENT. Cả hai dùng nguyên API v1 và DTO cũ. Download là attachment; preview trả 415 UNSUPPORTED_FILE_TYPE. PUT giữ nguyên MIME/định dạng và expectedVersion. Lưu FileID + version + SHA256 khi phát hành mẫu; khi in lại phiên khám, đọc GET /files/{id}/versions/{version}/download (quyền file.read). Không dùng bản mới nhất để in lại mẫu đã phát hành. Versioning lưu bytes gốc; CLINIC phải tự kiểm soát schema, quyền, script, external relationship, datasource và xử lý DevExpress/Word an toàn. File Storage không render, không fetch external resources.

| HTTP | Code | Thông báo |
|---|---|---|
| 422 | INVALID_DOCX_STRUCTURE | Cấu trúc mẫu Word không hợp lệ |
| 422 | INVALID_REPX_STRUCTURE | Cấu trúc mẫu DevExpress không hợp lệ |
| 422 | UNSAFE_XML_CONTENT | XML chứa DTD/entity bị cấm |
| 422 | UNSAFE_ZIP_CONTENT | ZIP có cấu trúc hoặc nội dung bị cấm |
| 413 | ZIP_EXPANSION_LIMIT_EXCEEDED | Vượt giới hạn giải nén |
| 413 | XML_COMPLEXITY_LIMIT_EXCEEDED | XML quá phức tạp |

Giới hạn: ZIP giải nén 100 MiB tổng, 20 MiB/entry, 2.000 entry, 100:1; XML 64 mức sâu, 100.000 node (tổng DOCX). D18 giữ nguyên. REPX cần root XtraReportsLayoutSerializer và metadata SerializerVersion hoặc ControlType; chưa đối chiếu mẫu thực tế CLINIC. Validation không phải xác minh an toàn khi render hay quét mã độc đầy đủ. Không đưa API Key xuống Angular, không cấp thêm quyền riêng cho DOCX/REPX.

Kiểm thử backend bằng fixture tổng hợp đạt; mẫu thật UI6, Windows/browser, tải thực tế và E2E CLINIC chưa kiểm thử. Không thay đổi CLINIC DB hoặc repository.
