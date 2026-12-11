import os
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
MONGO_URI = os.getenv("MONGO_URI")
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "min_card_db")


class _MemoryInsertOneResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class _MemoryInsertManyResult:
    def __init__(self, inserted_ids):
        self.inserted_ids = inserted_ids


class _MemoryCollection:
    def __init__(self):
        self._documents = []

    def find_one(self, query=None, projection=None):
        query = query or {}
        for document in self._documents:
            if all(document.get(key) == value for key, value in query.items()):
                return deepcopy(document)
        return None

    def delete_one(self, query):
        for index, document in enumerate(self._documents):
            if all(document.get(key) == value for key, value in query.items()):
                del self._documents[index]
                return type("_MemoryDeleteResult", (), {"deleted_count": 1})()
        return type("_MemoryDeleteResult", (), {"deleted_count": 0})()

    def update_one(self, query, update, upsert=False):
        for index, document in enumerate(self._documents):
            if all(document.get(key) == value for key, value in query.items()):
                set_values = update.get("$set", {})
                inc_values = update.get("$inc", {})
                push_values = update.get("$push", {})
                for key, value in set_values.items():
                    document[key] = deepcopy(value)
                for key, value in inc_values.items():
                    document[key] = document.get(key, 0) + value
                for key, value in push_values.items():
                    document.setdefault(key, []).append(deepcopy(value))
                self._documents[index] = document
                return type("_MemoryUpdateResult", (), {"matched_count": 1, "modified_count": 1})()
        if upsert:
            document = deepcopy(query)
            for key, value in update.get("$set", {}).items():
                document[key] = deepcopy(value)
            for key, value in update.get("$inc", {}).items():
                document[key] = document.get(key, 0) + value
            for key, value in update.get("$push", {}).items():
                document.setdefault(key, []).append(deepcopy(value))
            document.setdefault("_id", uuid4().hex)
            self._documents.append(document)
            return type(
                "_MemoryUpdateResult",
                (),
                {"matched_count": 0, "modified_count": 0, "upserted_id": document["_id"]},
            )()
        return type("_MemoryUpdateResult", (), {"matched_count": 0, "modified_count": 0})()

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
mongo_connected = False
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
    db = client[MONGO_DB_NAME]
    mongo_connected = True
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
    mongo_connected = False
    products_collection = _MemoryCollection()
    orders_collection = _MemoryCollection()
    users_collection = _MemoryCollection()
    shops_collection = _MemoryCollection()
    delivery_collection = _MemoryCollection()

products_col = products_collection
orders_col = orders_collection
users_col = users_collection