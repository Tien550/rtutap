# RTUtap — RS485/Modbus Tap Device

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![KiCad](https://img.shields.io/badge/KiCad-10.0-blue.svg)](https://www.kicad.org/)
[![Status](https://img.shields.io/badge/Status-PCB%20Complete-green.svg)]()
[![CI](https://github.com/Tien550/rtutap/actions/workflows/ci.yml/badge.svg)](https://github.com/Tien550/rtutap/actions/workflows/ci.yml)

Thiết bị tap (sniffer) và phân tích bus RS485/Modbus RTU sử dụng chip **AGM AG32VF303CCT6** (SoC tích hợp CPU 32-bit RISC-V 100MHz và FPGA nhúng trong cùng một đóng gói LQFP-48).

> **Dự án mã nguồn mở & Portfolio kỹ thuật:** Thiết kế hoàn chỉnh mạch in PCB với KiCad 10, phân tích tín hiệu vi sai, reverse-engineer sơ đồ mạch từ kit phát triển AGM AG32 thực tế, kết hợp firmware USB CDC và lõi xử lý phần cứng FPGA.

---

## Phối Cảnh Bo Mạch (3D Raytracing View)

![RTUtap 3D Isometric View](hardware/rtutap/rtutap_iso_3d.png)

*Mặt trên bo mạch RTUtap với cổng USB Type-C, vi điều khiển AG32, bộ nhớ Flash Quad-SPI, transceiver RS-485 và cọc đấu dây vặn ốc Phoenix Contact.*

---

## Tính Năng Nổi Bật

- **RS485/Modbus Tap không xâm lấn:** Đấu nối song song trực tiếp vào bus RS-485 mà không can thiệp hay ảnh hưởng đến giao tiếp của các thiết bị Master/Slave đang vận hành.
- **Phần cứng định thời $t_{1.5}$ và $t_{3.5}$ trên FPGA:** Nhận diện ranh giới khung truyền Modbus và vi phạm khoảng cách ký tự trực tiếp bằng bộ đếm phần cứng tốc độ cao, hoàn toàn miễn nhiễm với độ trễ (jitter/buffering) của hệ điều hành máy tính.
- **Gán nhãn thời gian microsecond (40-bit):** Mỗi byte trên bus được FPGA đóng dấu thời gian chính xác ở độ phân giải $1\text{ }\mu\text{s}$, cho phép đo chính xác thời gian đáp ứng (Response Time) của từng Slave node.
- **Tính toán CRC-16 on-the-fly:** Khối phần cứng tính mã kiểm tra CRC Modbus theo thời gian thực ngay khi từng byte đi qua.
- **An toàn chống phá bus (Formally Proven Safety):** Mạch điều khiển chân Driver Enable (DE) được kiểm chứng hình thức (SAT formal verification) và bổ sung trở pull-down $4.7\text{ k}\Omega$ vật lý, đảm bảo tuyệt đối không phát đè lên bus trong quá trình khởi động hoặc reset chip.
- **Giao tiếp máy tính tốc độ cao:** Kết nối qua cổng USB Type-C, truyền luồng sự kiện (event stream) qua chuẩn USB CDC hoặc vận hành như một USB-RS485 adapter công nghiệp.
- **Bộ nhớ Flash 8MB Quad-SPI:** Chip W25Q64JV tốc độ cao lưu trữ firmware, bitstream FPGA và dữ liệu log sự kiện.
- **Cổng Debug CMSIS-DAP 10-pin:** Hỗ trợ nạp bitstream và gỡ lỗi firmware trực tiếp qua 2-wire JTAG (TCK + TMS).
- **Bảo vệ toàn diện:** Chip ESD USBLC6-2SC6 trên đường USB Type-C, diode TVS SM712 chuyên dụng trên đường vi sai A/B, và cầu chì tự phục hồi PTC 500mA.

---

## Thông Số Kỹ Thuật

| Hạng mục | Thông số chi tiết |
| :--- | :--- |
| **Vi điều khiển chính (MCU + FPGA)** | AGM AG32VF303CCT6 (RISC-V RV32IMAFC @ 100MHz, 2K LUTs FPGA, 128KB SRAM, 256KB Flash) |
| **Transceiver RS-485** | MAX3485 (hoặc tương thích chân, hoạt động ở điện áp logic 3.3V) |
| **Bộ nhớ ngoài** | Winbond W25Q64JVSSIQ (8 MByte Quad-SPI Flash, 104MHz) |
| **Điện áp hoạt động** | 5V DC từ cổng USB-C (Hạ áp 3.3V qua LDO AMS1117-3.3 dòng tải 1A) |
| **Kích thước PCB** | $75\text{ mm} \times 50\text{ mm}$, bo tròn 4 góc bán kính $R = 3\text{ mm}$ |
| **Quy chuẩn mạch in** | 2 lớp đồng (Top / Bottom), phôi FR-4 chuẩn công nghiệp |
| **Cổng kết nối PC** | USB Type-C 16-pin (USB 2.0 Full-Speed 12 Mbps) |
| **Cổng kết nối Bus RS-485** | Terminal block vặn ốc Phoenix MKDS 1,5/2-5,08 (khoảng cách chân 5.08mm) |
| **Cổng nạp & Debug** | Chuẩn IDC 10-pin 2.54mm (hỗ trợ probe CMSIS-DAP / DAP-Link) |
| **Bảo vệ mạch** | Cầu chì tự phục hồi PTC 500mA, TVS SM712 (RS-485), USBLC6-2SC6 (USB) |

---

## Hướng Dẫn Đặt Gia Công Bo Mạch (JLCPCB / PCBWay)

Toàn bộ file sản xuất đã được kiểm tra DRC 0 lỗi và đóng gói sẵn sàng gửi nhà máy tại:  
📦 **[`hardware/rtutap/production/RTUtap_Gerber_v1.0.zip`](hardware/rtutap/production/RTUtap_Gerber_v1.0.zip)**

### Bảng thông số khuyến nghị khi đặt mạch tại JLCPCB:

| Mục cài đặt | Giá trị chọn | Ghi chú |
| :--- | :--- | :--- |
| **Base Material** | FR-4 | Chuẩn thông dụng |
| **Layers** | 2 Layers | 2 lớp đồng |
| **Dimensions** | $75\text{ mm} \times 50\text{ mm}$ | Kích thước bo mạch |
| **PCB Thickness** | 1.6 mm | Độ dày tiêu chuẩn |
| **Copper Weight** | 1 oz (35 µm) | Trọng lượng đồng chuẩn |
| **Track / Spacing** | Min 0.2mm (8mil) / 0.2mm | Mạch đã định tuyến đạt chuẩn |
| **Hole Size** | Min 0.3mm (Via $0.6\text{ mm} / 0.3\text{ mm}$) | Lỗ via chuẩn |
| **Solder Mask** | Green (hoặc màu tùy chọn) | Màu sơn phủ cách điện |
| **Silkscreen** | White | Chữ in lụa trắng sắc nét |
| **Surface Finish** | HASL with lead hoặc LeadFree HASL / ENIG | Mạ thiếc hoặc mạ vàng pad hàn |

Bạn có thể kéo thả trực tiếp file zip trên vào trang đặt hàng của **[JLCPCB](https://jlcpcb.com)**, **[PCBWay](https://www.pcbway.com)** hoặc kiểm tra trước trên **[Gerber-Viewer.com](https://gerber-viewer.com)**.

---

## Thông Tin Chip AGM AG32 & Lưu Ý Linh Kiện Hàn (PCBA)

- **Về dòng chip AG32:** Vi điều khiển AG32VF303CCT6 là sản phẩm của hãng AGM Micro (kết hợp lõi vi xử lý RISC-V và ma trận logic khả trình FPGA bên trong một khuôn đế bán dẫn). Chip tương thích footprint chuẩn LQFP-48.
- **Lưu ý khi đặt dịch vụ SMT Assembly (PCBA):**
  - Chip AGM AG32 thường thuộc danh mục **Consigned Parts** (linh kiện do khách hàng tự cung cấp/gửi đến kho JLCPCB/PCBWay hoặc mua thông qua đại lý linh kiện Trung Quốc như LCSC hoặc Taobao).
  - Tất cả các linh kiện còn lại trong danh mục [BOM 43 linh kiện](hardware/rtutap/production/bom.csv) (điện trở, tụ điện gốm, thạch anh 8MHz, diode TVS, LDO, flash W25Q64JV, transceiver MAX3485) đều là linh kiện thông dụng sẵn có trong kho (Basic / Extended Library).

---

## Cấu Trúc Thư Mục Dự Án

```text
rtutap/
├── .github/workflows/          # CI/CD tự động kiểm thử RTL, Host tool và KiCad DRC/ERC
├── docs/                       # Tài liệu thiết kế hệ thống, đo kiểm và đặc tả
│   ├── SPEC.md                 # Đặc tả kỹ thuật toàn diện của dự án
│   ├── technical_overview.md   # Báo cáo kỹ thuật chi tiết (đo Saleae, formal proof, SoC arch)
│   ├── ag32_devkit_netlist.md  # Bảng tra cứu netlist thực tế từ AGM AG32 Dev-Kit
│   └── bench/                  # Tập dữ liệu CSV thu thập từ Saleae Logic Analyzer (16 MS/s)
├── hardware/                   # THIẾT KẾ PHẦN CỨNG (KiCad 10)
│   └── rtutap/
│       ├── rtutap.kicad_pro    # File dự án KiCad
│       ├── rtutap.kicad_sch    # Sơ đồ nguyên lý Schematic
│       ├── rtutap.kicad_pcb    # Layout mạch in PCB (100% routed, 0 lỗi DRC)
│       ├── libs/               # Thư viện symbol custom cho AG32VF103
│       ├── production/         # Trọn bộ Gerber, Drill và bom.csv xuất xưởng
│       │   ├── RTUtap_Gerber_v1.0.zip
│       │   ├── bom.csv
│       │   └── gerber/         # 13 file lớp đồng, mặt nạ, in lụa, phay và lỗ khoan
│       ├── rtutap_iso_3d.png   # Ảnh render 3D góc nghiêng
│       └── rtutap_top_3d.png   # Ảnh render 3D mặt trên
├── host/                       # Phần mềm máy tính Python (CLI rtutap, Modbus decoder, unit tests)
├── platform/ag32/              # Mã nguồn nhúng cho vi điều khiển AG32 (TinyUSB CDC, wrapper APB)
├── rtl/                        # Mã nguồn Verilog-2005 của lõi FPGA rtutap_core (baud, crc, fifo...)
├── scripts/                    # Scripts tự động hóa đo kiểm, quét baudrate và phân tích logic
├── tb/                         # Bộ kiểm thử mô phỏng 204 test cases (cocotb + Verilator)
├── tools/esp32_modbus_slave/   # Thiết bị phát traffic Modbus giả lập trên ESP32 để soak test
├── LICENSE                     # Giấy phép nguồn mở MIT
├── Makefile                    # Makefile điều phối lint, test, formal proof
└── README.md                   # Tài liệu giới thiệu chính của repo
```

---

## Tài Liệu Tham Khảo Kỹ Thuật

- **[Tài liệu phân tích kỹ thuật chuyên sâu](docs/technical_overview.md):** Tổng hợp kiến trúc bus nội bộ, bảng đo đạc thực tế từ máy phân tích logic Saleae, và kết quả kiểm thử mutation testing 100% kill rate (591/591 mutants).
- **[Đặc tả kỹ thuật hệ thống (docs/SPEC.md)](docs/SPEC.md):** Tài liệu đặc tả đầy đủ kiến trúc RTL, các thanh ghi APB và giao thức USB CDC.
- **[Hướng dẫn mở dự án KiCad (hardware/rtutap/README.md)](hardware/rtutap/README.md):** Hướng dẫn mở dự án trên KiCad 10, cấu hình thư viện và phân bổ chân linh kiện.
- **[Dữ liệu đo thông mạch kit AG32 (docs/ag32_devkit_netlist.md)](docs/ag32_devkit_netlist.md):** Bảng netlist reverse-engineer từ kit AGM AG32 thực tế.

---

## Giấy Phép (License)

Dự án được phát hành theo giấy phép mã nguồn mở **[MIT License](LICENSE)** — Xem chi tiết tại file `LICENSE`.
