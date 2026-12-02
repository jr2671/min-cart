import os
from copy import deepcopy
from uuid import uuid4

from pymongo import MongoClient

MONGO_URI = os.getenv("MONGO_URI")


class _MemoryInsertOneResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class _MemoryInsertManyResult:
    def __init__(self, inserted_ids):
        self.inserted_ids = inserted_ids


class _MemoryCollection:
    def __init__(self):
        self._documents = []

    def find(self, query=None, projection=None):
        query = query or {}
        documents = [
            document
            for document in self._documents
            if all(document.get(key) == value for key, value in query.items())
        ]

        if projection is None:
            return deepcopy(documents)

        included_fields = {
            key for key, included in projection.items() if included and key != "_id"
        }
        include_fields = bool(included_fields) or (
            len(projection) == 1 and projection.get("_id")
        )
        projected_documents = []
        for document in documents:
            if include_fields:
                projected = {
                    key: deepcopy(document[key])
                    for key in included_fields
                    if key in document
                }
                if projection.get("_id", True) and "_id" in document:
                    projected["_id"] = deepcopy(document["_id"])
            else:
                excluded_fields = {
                    key for key, included in projection.items() if not included
                }
                projected = {
                    key: deepcopy(value)
                    for key, value in document.items()
                    if key not in excluded_fields
                }
            projected_documents.append(projected)
        return projected_documents

    def insert_many(self, documents):
        inserted_ids = []
        for document in documents:
            copied = deepcopy(document)
            copied.setdefault("_id", uuid4().hex)
            self._documents.append(copied)
            inserted_ids.append(copied["_id"])
        return _MemoryInsertManyResult(inserted_ids)

    def insert_one(self, document):
        copied = deepcopy(document)
        copied.setdefault("_id", uuid4().hex)
        self._documents.append(copied)
        return _MemoryInsertOneResult(copied["_id"])


client = None
db = None
products_collection = _MemoryCollection()
orders_collection = _MemoryCollection()
users_collection = _MemoryCollection()
shops_collection = _MemoryCollection()
delivery_collection = _MemoryCollection()

try:
    if not MONGO_URI:
        raise RuntimeError("MONGO_URI environment variable is not configured")

    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    db = client["min_card_db"]
    products_collection = db["products"]
    orders_collection = db["orders"]
    users_collection = db["users"]
    shops_collection = db["shops"]
    delivery_collection = db["delivery_partners"]

    print("MongoDB Atlas se safaltapoorvak jud gaya!")
except Exception as e:
    print("Database connection error:", e)
    if client is not None:
        client.close()
        client = None
    db = None
    products_collection = _MemoryCollection()
    orders_collection = _MemoryCollection()
    users_collection = _MemoryCollection()
    shops_collection = _MemoryCollection()
    delivery_collection = _MemoryCollection()