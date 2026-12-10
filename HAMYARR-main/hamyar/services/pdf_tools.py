import os
from pypdf import PdfReader, PdfWriter
import config


def _validate(path):
    reader=PdfReader(path, strict=False)
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                raise ValueError("فایل PDF رمزگذاری شده است و رمز آن در دسترس نیست.")
        except Exception as exc:
            raise ValueError("فایل PDF رمزگذاری شده است و قابل پردازش نیست.") from exc
    if len(reader.pages)>config.MAX_PDF_PAGES:
        raise ValueError(f"تعداد صفحات از سقف {config.MAX_PDF_PAGES} بیشتر است.")
    return reader


def merge_pdfs(pdf_paths, output_path):
    writer=PdfWriter()
    total_pages=0
    for path in pdf_paths:
        reader=_validate(path)
        total_pages += len(reader.pages)
        if total_pages > config.MAX_PDF_PAGES:
            raise ValueError(f"مجموع صفحات فایل‌ها از سقف {config.MAX_PDF_PAGES} بیشتر است.")
        for page in reader.pages: writer.add_page(page)
    with open(output_path,"wb") as f: writer.write(f)
    return output_path


def split_pdf(pdf_path, output_path, start_page, end_page):
    reader=_validate(pdf_path)
    total=len(reader.pages)
    if start_page<1 or end_page<start_page or end_page>total:
        raise ValueError(f"بازه نامعتبر است؛ فایل {total} صفحه دارد.")
    writer=PdfWriter()
    for i in range(start_page-1,end_page): writer.add_page(reader.pages[i])
    with open(output_path,"wb") as f: writer.write(f)
    return output_path


def pdf_to_images(pdf_path, output_dir):
    from pdf2image import convert_from_path
    reader=_validate(pdf_path)
    paths=[]
    for page_no in range(1,len(reader.pages)+1):
        images=convert_from_path(pdf_path,dpi=130,first_page=page_no,last_page=page_no)
        if not images: continue
        path=os.path.join(output_dir,f"page_{page_no}.jpg")
        images[0].save(path,"JPEG",quality=85)
        images[0].close()
        paths.append(path)
    return paths
