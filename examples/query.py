"""Run after installing a dataset or setting OPENPATENT_DATA."""
from openpatent.query import Patents

db = Patents()
result = db.search("机器人", limit=3)
print(result["snapshotId"], "sample:", result["subset"])
for hit in result["items"]:
    print(hit["applicationNumber"], hit["patentName"])
