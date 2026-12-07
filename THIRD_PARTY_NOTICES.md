# 외부 라이브러리 고지 (검토용 초안)

이 저장소는 아래 패키지를 **포함하지 않습니다**. 사용자가 `RUN_WIZARD.bat` 또는 `pip install -r requirements.txt`로 공식 PyPI에서 직접 설치합니다. 버전과 라이선스 표기는 2026-12-01에 공식 PyPI 휠의 메타데이터에서 확인했습니다. 각 패키지의 라이선스 원문은 설치된 패키지의 `*.dist-info/licenses` 폴더와 PyPI 페이지에 있습니다.

| 패키지 | 확인 버전 | 라이선스 표기 | 사용 방식 |
|---|---|---|---|
| PyMuPDF (fitz) | 1.26.7 | GNU AGPL 3.0 또는 Artifex 상용 라이선스(이중) | 원문 PDF 열기·해시·쪽 이미지·텍스트 추출(필수) |
| pdfplumber | 0.11.11 | MIT | 표 추출·이중 추출 비교(필수) |
| pdfminer.six | 20260107 | MIT | pdfplumber 의존 |
| pypdfium2 | 5.15.2 | BSD-3-Clause, Apache-2.0 및 포함 구성요소 라이선스 | pdfplumber 의존 |
| Pillow | 13.0.0 | MIT-CMU | pdfplumber 의존 |
| openpyxl | 3.1.5 | MIT | Excel 설계서 작성(필수) |
| et_xmlfile | 2.0.0 | MIT | openpyxl 의존 |
| requests | 2.34.2 | Apache-2.0 (NOTICE 포함) | 선택 기능(AI 연결) |
| urllib3 | 2.8.0 | MIT | requests 의존 |
| idna | 3.20 | BSD-3-Clause | requests 의존 |
| charset-normalizer | 3.5.3 | MIT | requests 의존 |
| certifi | 2026.11.20 | MPL-2.0 | requests 의존 |
| cryptography | 50.0.2 | Apache-2.0 또는 BSD-3-Clause | pdfminer.six 의존 |
| cffi | 2.1.1 | MIT-0 | cryptography 의존 |
| pycparser | 3.12 | BSD-3-Clause | cffi 의존 |

## 공개 전 결정이 필요한 사항

- **PyMuPDF(AGPL 3.0)**: 이 프로그램은 PyMuPDF를 직접 import합니다. 소스를 공개 저장소로 배포하는 경우 AGPL 3.0과 양립하는 방식(프로젝트 라이선스 선택, 소스 제공)을 따르거나 Artifex 상용 라이선스를 검토해야 합니다. 프로젝트 라이선스는 아직 정하지 않았습니다.
- 패키지를 이 저장소에 넣어 재배포(휠·설치본 동봉)하면 각 패키지의 라이선스 사본과 NOTICE를 함께 제공해야 합니다. 현재 공개 후보는 패키지를 동봉하지 않습니다.
- 이 문서는 법률 검토가 아닙니다. 공개 전 사용자 또는 소속 기관의 확인이 필요합니다.
