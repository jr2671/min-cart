from store.db import products_col
from store.db import mongo_connected

PRODUCT_IMAGE_LABELS = ("Front", "Back", "Left", "Right", "Upper")

IMAGE_URLS = {
    "groceries": "https://images.unsplash.com/photo-1542838132-92c53300491e?auto=format&fit=crop&w=400&q=80",
    "rice": "https://images.unsplash.com/photo-1586201375761-83865001e31c?auto=format&fit=crop&w=400&q=80",
    "oil": "https://images.unsplash.com/photo-1474979266404-7eaacbcd87c5?auto=format&fit=crop&w=400&q=80",
    "tea": "https://images.unsplash.com/photo-1556679343-c7306c1976bc?auto=format&fit=crop&w=400&q=80",
    "dairy": "https://images.unsplash.com/photo-1563636619-e9143da7973b?auto=format&fit=crop&w=400&q=80",
    "snacks": "https://images.unsplash.com/photo-1566478989037-eec170784d0b?auto=format&fit=crop&w=400&q=80",
    "noodles": "https://images.unsplash.com/photo-1555949258-eb67b1ef0ceb?auto=format&fit=crop&w=400&q=80",
    "notebook": "https://images.unsplash.com/photo-1517842645767-c639042777db?auto=format&fit=crop&w=400&q=80",
    "writing": "https://images.unsplash.com/photo-1455390582262-044cdead277a?auto=format&fit=crop&w=400&q=80",
    "stationery": "https://images.unsplash.com/photo-1531346878377-a5be20888e57?auto=format&fit=crop&w=400&q=80",
    "spices": "https://images.unsplash.com/photo-1596040033229-a9821ebd058d?auto=format&fit=crop&w=400&q=80",
}

sample_products = [
    {"name": "Aashirvaad Atta 5kg", "price": 240, "category": "Groceries", "image": IMAGE_URLS["rice"]},
    {"name": "Classmate Notebook", "price": 60, "category": "Stationery", "image": IMAGE_URLS["notebook"]},
    {"name": "Amul Taaza Milk 1L", "price": 56, "category": "Daily Essentials", "image": IMAGE_URLS["dairy"]},
]

new_products = [
    {"name": "Test Item", "price": 1, "category": "Groceries", "stock": 50, "image": IMAGE_URLS["groceries"]},
    {"name": "Tata Salt (Namak) 1kg", "price": 28, "category": "Groceries", "stock": 50, "image": IMAGE_URLS["spices"]},
    {"name": "Fortune Mustard Oil (Sarso Tel) 1L", "price": 160, "category": "Groceries", "stock": 40, "image": IMAGE_URLS["oil"]},
    {"name": "Fortune Refined Oil 1L", "price": 145, "category": "Groceries", "stock": 40, "image": IMAGE_URLS["oil"]},
    {"name": "India Gate Basmati Rice 1kg", "price": 115, "category": "Groceries", "stock": 35, "image": IMAGE_URLS["rice"]},
    {"name": "Tata Sampann Toor Dal 1kg", "price": 165, "category": "Groceries", "stock": 30, "image": IMAGE_URLS["rice"]},
    {"name": "Sugar (Chini) 1kg", "price": 46, "category": "Groceries", "stock": 60, "image": IMAGE_URLS["spices"]},
    {"name": "Maggi Noodles (Pack of 4)", "price": 56, "category": "Groceries", "stock": 80, "image": IMAGE_URLS["noodles"]},
    {"name": "Parle-G Gold Biscuits 250g", "price": 30, "category": "Groceries", "stock": 100, "image": IMAGE_URLS["snacks"]},
    {"name": "Red Label Tea (Chai Patti) 250g", "price": 140, "category": "Groceries", "stock": 45, "image": IMAGE_URLS["tea"]},
    {"name": "Amul Butter 100g", "price": 60, "category": "Groceries", "stock": 25, "image": IMAGE_URLS["dairy"]},
    {"name": "Haldiram Aloo Bhujia 200g", "price": 55, "category": "Groceries", "stock": 50, "image": IMAGE_URLS["snacks"]},
    {"name": "Everest Garam Masala 100g", "price": 92, "category": "Groceries", "stock": 40, "image": IMAGE_URLS["spices"]},
    {"name": "Classmate Spiral Notebook (200 Pages)", "price": 95, "category": "Stationery", "stock": 60, "image": IMAGE_URLS["notebook"]},
    {"name": "Reynolds Trimax Blue Gel Pen", "price": 60, "category": "Stationery", "stock": 100, "image": IMAGE_URLS["writing"]},
    {"name": "Cello Butterflow Ball Pen (Pack of 5)", "price": 50, "category": "Stationery", "stock": 90, "image": IMAGE_URLS["writing"]},
    {"name": "Apsara Platinum Pencils (Pack of 10)", "price": 65, "category": "Stationery", "stock": 70, "image": IMAGE_URLS["stationery"]},
    {"name": "Nataraj Eraser & Sharpener Combo", "price": 25, "category": "Stationery", "stock": 80, "image": IMAGE_URLS["stationery"]},
    {"name": "Camlin Geometry Box", "price": 120, "category": "Stationery", "stock": 35, "image": IMAGE_URLS["stationery"]},
    {"name": "Fevicol MR Glue 50g", "price": 30, "category": "Stationery", "stock": 60, "image": IMAGE_URLS["stationery"]},
    {"name": "Fevistick Glue Stick 15g", "price": 45, "category": "Stationery", "stock": 50, "image": IMAGE_URLS["stationery"]},
    {"name": "Doms Sketch Pens (12 Shades)", "price": 40, "category": "Stationery", "stock": 55, "image": IMAGE_URLS["stationery"]},
    {"name": "A4 Copier Paper (100 Sheets)", "price": 110, "category": "Stationery", "stock": 40, "image": IMAGE_URLS["notebook"]},
    {"name": "Luxor Highlighter Pen (Pack of 4)", "price": 80, "category": "Stationery", "stock": 45, "image": IMAGE_URLS["stationery"]},
    {"name": "Kangaro Stapler No. 10 with Pins", "price": 75, "category": "Stationery", "stock": 30, "image": IMAGE_URLS["writing"]},
]

def with_product_images(product):
    product = dict(product)
    main_image = str(product.get("image") or product.get("image_url") or "").strip()
    raw_images = product.get("images")
    if not isinstance(raw_images, list):
        raw_images = []
    images = []
    for index, item in enumerate(raw_images[:5]):
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("image_url") or "").strip()
        if not url:
            continue
        label = str(item.get("label") or PRODUCT_IMAGE_LABELS[index]).strip()
        label = "Upper" if label.casefold() == "top" else label
        images.append({"label": label, "url": url})
    if main_image:
        images = [image for image in images if image["url"] != main_image]
        images.insert(0, {"label": "Front", "url": main_image})
    product["image"] = main_image
    product["image_url"] = main_image
    product["images"] = images
    return product

def seed_products():
    if not mongo_connected:
        raise RuntimeError(
            "MongoDB is unavailable. Set a valid MONGO_URI in backend/.env and try again."
        )

    for product in sample_products + new_products:
        product = with_product_images(product)
        products_col.update_one(
            {"name": product["name"]},
            {"$set": product},
            upsert=True,
        )

    print(f"{len(new_products)} new products are available in min_cart_db.products.")


if __name__ == "__main__":
    seed_products()