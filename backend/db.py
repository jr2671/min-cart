import os

from pymongo import MongoClient

MONGO_URI = os.getenv("MONGO_URI")


class _MemoryCollection:
    def __init__(self):
        self._documents = []

    def find(self, query=None, projection=None):
        return [dict(document) for document in self._documents]

    def insert_many(self, documents):
        inserted = []
        for document in documents:
            copied = dict(document)
            self._documents.append(copied)
            inserted.append(copied)
        return inserted

    def insert_one(self, document):
        copied = dict(document)
        self._documents.append(copied)
        return copied

client = None
db = None
products_collection = None
orders_collection = None
users_collection = None
shops_collection = None
delivery_collection = None

try:
    if not MONGO_URI:
        raise RuntimeError("MONGO_URI environment variable is not configured")

    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    db = client["quickmart_db"]
    products_collection = db["products"]
    orders_collection = db["orders"]
    users_collection = db["users"]
    shops_collection = db["shops"]
    delivery_collection = db["delivery_partners"]

    print("MongoDB Atlas se safaltapoorvak jud gaya!")
except Exception as e:
    print("Database connection error:", e)
    products_collection = _MemoryCollection()
    orders_collection = _MemoryCollection()