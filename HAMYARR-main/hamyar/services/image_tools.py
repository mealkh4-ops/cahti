from PIL import Image
import qrcode

def compress_image(input_path, output_path, quality=60):
    img = Image.open(input_path)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    img.save(output_path, "JPEG", quality=quality, optimize=True)
    return output_path

def images_to_pdf(image_paths, output_path):
    images=[]
    try:
        for path in image_paths:
            with Image.open(path) as source:
                images.append(source.convert("RGB"))
        if not images: return None
        images[0].save(output_path, save_all=True, append_images=images[1:])
        return output_path
    finally:
        for image in images: image.close()

def generate_qr(text, output_path):
    qr = qrcode.QRCode(box_size=10, border=4)
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    img.save(output_path)
    return output_path
