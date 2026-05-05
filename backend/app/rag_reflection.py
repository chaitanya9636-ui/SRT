# import os
# import faiss
# import numpy as np
# from fastapi import APIRouter, Form

# from sentence_transformers import SentenceTransformer
# from groq import Groq

# from app.db import get_reflection_collection

# # -----------------------------
# # CONSTANTS
# # -----------------------------
# FAISS_INDEX_PATH = "faiss.index"
# VECTOR_DIM = 768
# CHUNK_SIZE = 350
# CHUNK_OVERLAP = 60
# EMBED_MODEL_LOCAL = "all-mpnet-base-v2"

# router = APIRouter(prefix="/api/reflection", tags=["Reflection Search (RAG)"])

# # -----------------------------
# # MODELS
# # -----------------------------
# sentence_model = SentenceTransformer(EMBED_MODEL_LOCAL)

# try:
#     groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
#     GROQ_MODEL = os.getenv(
#         "GROQ_MODEL",
#         "meta-llama/llama-4-scout-17b-16e-instruct"
#     )
# except Exception:
#     groq_client = None
#     GROQ_MODEL = None

# # -----------------------------
# # FAISS SETUP
# # -----------------------------
# def load_faiss():
#     if os.path.exists(FAISS_INDEX_PATH):
#         try:
#             return faiss.read_index(FAISS_INDEX_PATH)
#         except Exception:
#             pass
#     return faiss.IndexFlatL2(VECTOR_DIM)

# faiss_index = load_faiss()

# mongo_db = get_reflection_collection().database
# payload_collection = mongo_db["faiss_payloads"]

# # -----------------------------
# # HELPERS
# # -----------------------------
# def chunk_text(text: str):
#     words = text.split()
#     chunks = []
#     i = 0
#     while i < len(words):
#         chunk = " ".join(words[i:i + CHUNK_SIZE])
#         if len(chunk.strip()) > 20:
#             chunks.append(chunk)
#         i += CHUNK_SIZE - CHUNK_OVERLAP
#     return chunks

# def embed_text(text: str):
#     return sentence_model.encode(text or "").astype("float32")

# def save_payload(reflection_id: str, payload_doc: dict):
#     payload_doc["_id"] = reflection_id
#     payload_collection.replace_one(
#         {"_id": reflection_id},
#         payload_doc,
#         upsert=True
#     )

# def find_payload_by_vector_id(vector_id: int):
#     return payload_collection.find_one({"chunks.vector_id": vector_id})

# # -----------------------------
# # INDEX REFLECTION INTO FAISS
# # -----------------------------
# def index_reflection(reflection_doc: dict, questions: dict):
#     """
#     Index a reflection into FAISS and store ONLY FAISS references in MongoDB.
#     """
#     global faiss_index

#     vectors = []
#     chunk_refs = []

   
#     for q_key in ["Question1", "Question2", "Question3"]:
#         answers = reflection_doc["Answers"][q_key]["answers"]

#         for ai, ans in enumerate(answers):
#             # ✅ ADD THIS GUARD (THIS IS THE FIX)
#             if not ans or not ans.strip():
#                 continue

#             for ci, chunk in enumerate(chunk_text(ans)):
#                 vectors.append(embed_text(chunk))
#                 chunk_refs.append({
#                     "question_key": q_key,
#                     "answer_index": ai,
#                     "chunk_index": ci
#                 })


#     if not vectors:
#         return

#     vectors_np = np.array(vectors, dtype="float32")
#     start_idx = faiss_index.ntotal

#     faiss_index.add(vectors_np)
#     faiss.write_index(faiss_index, FAISS_INDEX_PATH)

#     payload_doc = {"chunks": []}

#     for i, ref in enumerate(chunk_refs):
#         payload_doc["chunks"].append({
#             "question_key": ref["question_key"],
#             "answer_index": ref["answer_index"],
#             "chunk_index": ref["chunk_index"],
#             "vector_id": int(start_idx + i)
#         })

#     save_payload(reflection_doc["ReflectionID"], payload_doc)

# # -----------------------------
# # RAG SEARCH ENDPOINT
# # -----------------------------
# @router.post("/ask")
# def ask_reflection(question: str = Form(...), top_k: int = Form(6)):
#     global faiss_index

#     if faiss_index.ntotal == 0:
#         return {
#             "answer": "No reflections indexed yet.",
#             "sources_found": 0,
#             "relevant_reflections": []
#         }

#     query_vec = np.array([embed_text(question)], dtype="float32")
#     distances, indices = faiss_index.search(query_vec, top_k)

#     hits = []

#     for score, idx in zip(distances[0], indices[0]):
#         if idx == -1:
#             continue

#         vector_id = int(idx)
#         payload_doc = find_payload_by_vector_id(vector_id)
#         if not payload_doc:
#             continue

#         chunk = next(
#             (c for c in payload_doc["chunks"] if c["vector_id"] == vector_id),
#             None
#         )
#         if not chunk:
#             continue

#         hits.append({
#             "reflection_id": payload_doc["_id"],
#             "question_key": chunk["question_key"],
#             "answer_index": chunk["answer_index"],
#             "score": float(score)
#         })

#     if not hits:
#         return {
#             "answer": "No similar reflections found.",
#             "sources_found": 0,
#             "relevant_reflections": []
#         }

#     # -----------------------------
#     # RECONSTRUCT FULL CONTEXT
#     # -----------------------------
#     col = get_reflection_collection()
#     reflection_ids = list({h["reflection_id"] for h in hits})

#     reflections = {
#         r["ReflectionID"]: r
#         for r in col.find({"ReflectionID": {"$in": reflection_ids}})
#     }

#     context_blocks = []

#     for i, h in enumerate(hits, start=1):
#         ref = reflections.get(h["reflection_id"])
#         if not ref:
#             continue

#         name = ref.get("Name")
#         role = ref.get("RoleID")
#         date = ref.get("DateSubmitted")

#         q_text = ref["Answers"][h["question_key"]]["question"]
#         a_text = ref["Answers"][h["question_key"]]["answers"][h["answer_index"]]

#         context_blocks.append(
#             f"""{i}. Name: {name} (RoleID: {role}, Date: {date})
#    Question: {q_text}
#    Answer: {a_text}"""
#         )

#     context = "\n\n".join(context_blocks)

#     # -----------------------------
#     # SYSTEM PROMPT (STRICT)
#     # -----------------------------
#     system_prompt = f"""
# You are an internal HR and engineering assistant.

# User question:
# "{question}"

# Here are relevant past reflections from other employees:

# {context}

# Rules:
# - Use ONLY the people and information listed above.
# - Do NOT invent people, roles, dates, or issues.
# - If multiple employees faced the same issue, mention ALL of them.
# - Clearly state WHO faced the issue and WHEN.
# - If appropriate, suggest that the user can reach out to those people for help.
# - Be professional, supportive, and concise.
# """

#     if groq_client:
#         try:
#             response = groq_client.chat.completions.create(
#                 model=GROQ_MODEL,
#                 messages=[
#                     {"role": "system", "content": system_prompt},
#                     {"role": "user", "content": question}
#                 ],
#                 temperature=0.3,
#                 max_tokens=600
#             )
#             answer = response.choices[0].message.content.strip()
#         except Exception:
#             answer = "AI service unavailable."
#     else:
#         answer = "AI service not configured."

#     return {
#         "answer": answer,
#         "sources_found": len(hits),
#         "relevant_reflections": context_blocks
#     }
# # -----------------------------
# # REBUILD FAISS INDEX (SAFE)
# # -----------------------------
# def rebuild_faiss_index():
#     """
#     Rebuild FAISS index from MongoDB.
#     This guarantees no stale vectors after update/delete.
#     """
#     global faiss_index

#     col = get_reflection_collection()

#     # 1️⃣ Clear payloads
#     payload_collection.delete_many({})

#     # 2️⃣ Reset FAISS
#     faiss_index = faiss.IndexFlatL2(VECTOR_DIM)

#     # 3️⃣ Re-index all reflections
#     all_docs = list(col.find({}))

#     for doc in all_docs:
#         index_reflection(doc, {})  # questions not needed here

#     # 4️⃣ Persist index
#     faiss.write_index(faiss_index, FAISS_INDEX_PATH)



import os
import faiss
import numpy as np
from fastapi import APIRouter, Form

from sentence_transformers import SentenceTransformer
from groq import Groq

from app.db import get_reflection_collection

# -----------------------------
# CONSTANTS
# -----------------------------
FAISS_INDEX_PATH = "faiss.index"
VECTOR_DIM = 768
CHUNK_SIZE = 350
CHUNK_OVERLAP = 60
EMBED_MODEL_LOCAL = "all-mpnet-base-v2"

router = APIRouter(prefix="/api/reflection", tags=["Reflection Search (RAG)"])

# -----------------------------
# MODELS
# -----------------------------
sentence_model = SentenceTransformer(EMBED_MODEL_LOCAL)

try:
    groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
    GROQ_MODEL = os.getenv(
        "GROQ_MODEL",
        "meta-llama/llama-4-scout-17b-16e-instruct"
    )
except Exception:
    groq_client = None
    GROQ_MODEL = None

# -----------------------------
# FAISS SETUP
# -----------------------------
def load_faiss():
    if os.path.exists(FAISS_INDEX_PATH):
        try:
            return faiss.read_index(FAISS_INDEX_PATH)
        except Exception:
            pass
    return faiss.IndexFlatL2(VECTOR_DIM)

faiss_index = load_faiss()

# Lazy initialisation — avoids crashing at import time if MongoDB /
# environment variables are not yet available.
_payload_collection = None

def get_payload_collection():
    global _payload_collection
    if _payload_collection is None:
        mongo_db = get_reflection_collection().database
        _payload_collection = mongo_db["faiss_payloads"]
    return _payload_collection

# -----------------------------
# HELPERS
# -----------------------------
def chunk_text(text: str):
    words = text.split()
    chunks = []
    i = 0
    while i < len(words):
        chunk = " ".join(words[i:i + CHUNK_SIZE])
        if len(chunk.strip()) > 20:
            chunks.append(chunk)
        i += CHUNK_SIZE - CHUNK_OVERLAP
    return chunks

def embed_text(text: str):
    return sentence_model.encode(text or "").astype("float32")

def save_payload(reflection_id: str, payload_doc: dict):
    payload_doc["_id"] = reflection_id
    get_payload_collection().replace_one(
        {"_id": reflection_id},
        payload_doc,
        upsert=True
    )

def find_payload_by_vector_id(vector_id: int):
    return get_payload_collection().find_one({"chunks.vector_id": vector_id})

# -----------------------------
# INDEX REFLECTION INTO FAISS
# -----------------------------
def index_reflection(reflection_doc: dict, questions: dict):
    """
    Index a reflection into FAISS and store ONLY FAISS references in MongoDB.
    """
    global faiss_index

    vectors = []
    chunk_refs = []

   
    for q_key in ["Question1", "Question2", "Question3"]:
        answers = reflection_doc["Answers"][q_key]["answers"]

        for ai, ans in enumerate(answers):
            # ✅ ADD THIS GUARD (THIS IS THE FIX)
            if not ans or not ans.strip():
                continue

            for ci, chunk in enumerate(chunk_text(ans)):
                vectors.append(embed_text(chunk))
                chunk_refs.append({
                    "question_key": q_key,
                    "answer_index": ai,
                    "chunk_index": ci
                })


    if not vectors:
        return

    vectors_np = np.array(vectors, dtype="float32")
    start_idx = faiss_index.ntotal

    faiss_index.add(vectors_np)
    faiss.write_index(faiss_index, FAISS_INDEX_PATH)

    payload_doc = {"chunks": []}

    for i, ref in enumerate(chunk_refs):
        payload_doc["chunks"].append({
            "question_key": ref["question_key"],
            "answer_index": ref["answer_index"],
            "chunk_index": ref["chunk_index"],
            "vector_id": int(start_idx + i)
        })

    save_payload(reflection_doc["ReflectionID"], payload_doc)

# -----------------------------
# RAG SEARCH ENDPOINT
# -----------------------------
@router.post("/ask")
def ask_reflection(question: str = Form(...), top_k: int = Form(6)):
    global faiss_index

    if faiss_index.ntotal == 0:
        return {
            "answer": "No reflections indexed yet.",
            "sources_found": 0,
            "relevant_reflections": []
        }

    query_vec = np.array([embed_text(question)], dtype="float32")
    distances, indices = faiss_index.search(query_vec, top_k)

    hits = []

    for score, idx in zip(distances[0], indices[0]):
        if idx == -1:
            continue

        vector_id = int(idx)
        payload_doc = find_payload_by_vector_id(vector_id)
        if not payload_doc:
            continue

        chunk = next(
            (c for c in payload_doc["chunks"] if c["vector_id"] == vector_id),
            None
        )
        if not chunk:
            continue

        hits.append({
            "reflection_id": payload_doc["_id"],
            "question_key": chunk["question_key"],
            "answer_index": chunk["answer_index"],
            "score": float(score)
        })

    if not hits:
        return {
            "answer": "No similar reflections found.",
            "sources_found": 0,
            "relevant_reflections": []
        }

    # -----------------------------
    # RECONSTRUCT FULL CONTEXT
    # -----------------------------
    col = get_reflection_collection()
    reflection_ids = list({h["reflection_id"] for h in hits})

    reflections = {
        r["ReflectionID"]: r
        for r in col.find({"ReflectionID": {"$in": reflection_ids}})
    }

    context_blocks = []

    for i, h in enumerate(hits, start=1):
        ref = reflections.get(h["reflection_id"])
        if not ref:
            continue

        name = ref.get("Name")
        role = ref.get("RoleID")
        date = ref.get("DateSubmitted")

        q_text = ref["Answers"][h["question_key"]]["question"]
        a_text = ref["Answers"][h["question_key"]]["answers"][h["answer_index"]]

        context_blocks.append(
            f"""{i}. Name: {name} (RoleID: {role}, Date: {date})
   Question: {q_text}
   Answer: {a_text}"""
        )

    context = "\n\n".join(context_blocks)

    # -----------------------------
    # SYSTEM PROMPT (STRICT)
    # -----------------------------
    system_prompt = f"""
You are an internal HR and engineering assistant.

User question:
"{question}"

Here are relevant past reflections from other employees:

{context}

Rules:
- Use ONLY the people and information listed above.
- Do NOT invent people, roles, dates, or issues.
- If multiple employees faced the same issue, mention ALL of them.
- Clearly state WHO faced the issue and WHEN.
- If appropriate, suggest that the user can reach out to those people for help.
- Be professional, supportive, and concise.
"""

    if groq_client:
        try:
            response = groq_client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": question}
                ],
                temperature=0.3,
                max_tokens=600
            )
            answer = response.choices[0].message.content.strip()
        except Exception:
            answer = "AI service unavailable."
    else:
        answer = "AI service not configured."

    return {
        "answer": answer,
        "sources_found": len(hits),
        "relevant_reflections": context_blocks
    }
# -----------------------------
# REBUILD FAISS INDEX (SAFE)
# -----------------------------
def rebuild_faiss_index():
    """
    Rebuild FAISS index from MongoDB.
    This guarantees no stale vectors after update/delete.
    """
    global faiss_index

    col = get_reflection_collection()

    # 1️⃣ Clear payloads
    get_payload_collection().delete_many({})

    # 2️⃣ Reset FAISS
    faiss_index = faiss.IndexFlatL2(VECTOR_DIM)

    # 3️⃣ Re-index all reflections
    all_docs = list(col.find({}))

    for doc in all_docs:
        index_reflection(doc, {})  # questions not needed here

    # 4️⃣ Persist index
    faiss.write_index(faiss_index, FAISS_INDEX_PATH)