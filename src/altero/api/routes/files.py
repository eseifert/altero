"""Attachment files.

Uploading takes three requests: authorize, send the bytes, register. Upstream
hands out an S3 URL for the middle step; altero takes the bytes itself, so the
authorization step points back here.
"""

from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response

from altero.api.bodylimit import UPLOAD_OVERHEAD
from altero.api.deps import (
    AccessDep,
    BaseUrlDep,
    FileReadableLibraryDep,
    FileWritableLibraryDep,
    SessionDep,
    UploadLimitDep,
    lock_and_authenticate,
    refuse_key_in_url,
)
from altero.api.fileserving import attachment_response
from altero.api.jsonresponse import JSONResponse
from altero.api.responses import library_headers
from altero.errors import (
    InvalidInputError,
    NotFoundError,
    PreconditionFailedError,
    RequestTooLargeError,
)
from altero.models import Item, Library
from altero.services import auth, storage, writes
from altero.services import items as items_service

router = APIRouter(tags=["files"])

#: How much of a form's file part is read at a time.
UPLOAD_CHUNK_BYTES = 1024 * 1024


#: Every route here that takes an API key is a file URL; see `refuse_key_in_url`.
NO_KEY_IN_URL = [Depends(refuse_key_in_url)]


def _storage_root(request: Request) -> Path:
    return Path(request.app.state.settings.storage_path)


@router.post("/users/{user_id}/items/{item_key}/file", dependencies=NO_KEY_IN_URL)
@router.post("/groups/{group_id}/items/{item_key}/file", dependencies=NO_KEY_IN_URL)
async def upload_file(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: FileWritableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
    limit: UploadLimitDep,
) -> Response:
    """Authorize an upload, or register one that has finished.

    Which of the two this is depends on whether the body carries ``upload``,
    matching the protocol the client already speaks.
    """
    form = {key: str(value) for key, value in (await request.form()).items()}

    if upload_key := form.get("upload"):
        item = await _attachment(session, library, item_key, access)
        # The stored file is read back before the library is locked rather than
        # under the lock: for a large file that takes long enough that every
        # other writer to the library -- on SQLite, to the database -- would
        # wait on it. The store is addressed by digest and written whole, so
        # nothing it concludes can be undone in between.
        upload = await storage.get_upload(session, upload_key)
        await storage.confirm_upload(upload, item, _storage_root(request))
        # Nothing read so far is believed under the lock: the item may since
        # have been given another digest by a competing registration.
        library, access, _ = await _lock_file_writable(request, session, library)
        # Asked again under the lock: a registration that finished meanwhile
        # consumed the token, and a retry of it is told so.
        upload = await storage.get_upload(session, upload_key, fresh=True)
        item = await _attachment(session, library, item_key, access)
        # Upstream asks the same of a registration as of an authorization. Two
        # clients may each have been authorized against the same file; the
        # second to register would otherwise replace the first's unseen, and
        # the first would download the second's file over its own edit.
        if refused := _unmet_precondition(request, item):
            return refused
        version = await writes.bump_library_version(session, library)
        await storage.register(session, item, upload, version)
        await session.commit()
        return Response(status_code=204, headers=library_headers(version))

    library, access, credential = await _lock_file_writable(request, session, library)
    item = await _attachment(session, library, item_key, access)

    if refused := _unmet_precondition(request, item):
        return refused
    declared = storage.parse_authorization(form)
    if declared["filesize"] > limit:
        raise RequestTooLargeError("File is too large")

    result = await storage.authorize(
        session,
        library,
        item,
        declared,
        _storage_root(request),
        base_url,
        as_form=form.get("params") == "1",
        permit=access,
        credential=credential,
    )

    if "exists" in result:
        # Nothing to send, so the attachment is already up to date.
        version = await writes.bump_library_version(session, library)
        item.version = version
        await session.commit()
        return JSONResponse(result, headers=library_headers(version))

    await session.commit()
    return JSONResponse(result, headers=library_headers(library.version))


def _unmet_precondition(request: Request, item: Item) -> Response | None:
    """Answer 412 unless the client's idea of the attached file is current.

    A missing precondition raises instead, and is answered 428.
    """
    try:
        storage.check_preconditions(
            item,
            request.headers.get("If-Match"),
            request.headers.get("If-None-Match"),
            _storage_root(request),
        )
    except PreconditionFailedError as error:
        # ZFS distinguishes a competing upload from a missing remote file by
        # this header. Upstream names the attachment's version, not the library.
        headers = library_headers(item.version) if storage.current_md5(item) else {}
        return PlainTextResponse(error.message, status_code=412, headers=headers)
    return None


async def _lock_file_writable(
    request: Request, session: AsyncSession, library: Library
) -> tuple[Library, auth.Access, auth.Credential | None]:
    """Lock the library, and ask again whether files may be put in it."""
    library, credential = await lock_and_authenticate(request, session, library)
    access = await auth.get_access(session, library, credential)
    await auth.require_file_write(session, library, credential, access)
    return library, access, credential


async def _attachment(
    session: AsyncSession, library: Library, item_key: str, access: auth.Access
) -> Item:
    """The attachment a file is being put on, if the caller may change it.

    Putting bytes on an attachment is a change to that attachment, so a member
    restricted to their own items is held to the same line here as anywhere
    else. The group's own `fileEditing` policy has already been applied.
    """
    item = await items_service.get_item(session, library, item_key, permit=access)
    access.require_change(item.created_by_user_id)
    return item


#: Fields a mobile application's upload form carries beside the file.
FORM_FIELDS = 16

#: The most one of those fields may hold.
FORM_FIELD_BYTES = 64 * 1024

#: File parts a form may carry: the file, and `key` from the authorization's
#: `params`, which pyzotero sends as a file part rather than a field. The body
#: limit caps them together.
FORM_FILES = 2


@router.post("/storage/upload/{upload_key}")
async def receive_upload(
    upload_key: str, request: Request, session: SessionDep, limit: UploadLimitDep
) -> Response:
    """Take the bytes of an authorized upload.

    This stands in for the storage service the upstream server hands out. The
    upload key is the credential: it was issued to a request that had already
    proved it may write to the library.
    """
    upload = await storage.get_upload(session, upload_key)
    # The connection goes back to the pool before the body is read: a client
    # may take minutes to send it, and a few slow ones would otherwise hold
    # every pooled connection while other requests waited for one. What the
    # token promised stays readable, as the session does not expire on commit.
    await session.commit()

    multipart = _is_multipart(request)
    declared = request.headers.get("Content-Length", "")
    # A form wraps the file in a little more; the allowance is the body
    # limit's, which counts what arrives whatever the header said.
    allowed = limit + UPLOAD_OVERHEAD if multipart else limit
    if declared.isdigit() and len(declared) < 20 and int(declared) > allowed:
        # Refused before a byte is read.
        raise RequestTooLargeError("File is too large")

    if multipart:
        # The file and the few fields beside it. `max_part_size` bounds what a
        # field other than the file may hold in memory; it was the upload
        # limit, so a field could take a gigabyte.
        async with request.form(
            max_files=FORM_FILES, max_fields=FORM_FIELDS, max_part_size=FORM_FIELD_BYTES
        ) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile):
                raise InvalidInputError("No file provided")
            await storage.receive_file(
                _storage_root(request), upload, _read_part(file), limit=limit
            )
    else:
        await storage.receive_file(_storage_root(request), upload, _read_body(request), limit=limit)
    # Asked again: the item, and its authorization with it, may have been
    # deleted while the bytes arrived. They stay in the store, unreferenced,
    # for the sweep of unused files.
    upload = await storage.get_upload(session, upload_key, fresh=True)
    upload.received = True
    await session.commit()

    return Response(status_code=201)


def _is_multipart(request: Request) -> bool:
    """Whether the file comes as a form rather than as the body.

    The desktop client sends the bytes as the body. The mobile applications,
    having asked for a form with ``params=1``, send ``multipart/form-data``
    with the file in a part named ``file``, beside the form's fields.
    """
    return request.headers.get("Content-Type", "").lower().startswith("multipart/form-data")


async def _read_body(request: Request) -> AsyncIterator[bytes]:
    async for chunk in request.stream():
        if chunk:
            yield chunk


async def _read_part(file: UploadFile) -> AsyncIterator[bytes]:
    while chunk := await file.read(UPLOAD_CHUNK_BYTES):
        yield chunk


async def _file_response(item: Item, root: Path, *, expected_md5: str | None = None) -> Response:
    """Return the bytes attached to an item, described as what they are.

    One definition, so the route behind an API key and the route behind a
    download permission cannot come to disagree about what a file is called or
    what it holds.
    """
    path, fields = await storage.stored_file(item, root)

    if expected_md5 is not None and item.registered_md5 != expected_md5:
        # The file moved on between the redirect and this request. Serving the
        # new bytes would break the promise the 302 made in `Zotero-File-MD5`.
        raise NotFoundError("File not found")

    if item.registered_zip:
        # Describing the archive as the file it holds would be a lie in the one
        # header a browser acts on.
        return FileResponse(path, media_type="application/zip", filename=f"{item.key}.zip")

    return FileResponse(
        path,
        media_type=storage.served_content_type(fields, charset=False),
        filename=fields.get("filename") or item.key,
    )


@router.get("/users/{user_id}/items/{item_key}/file", dependencies=NO_KEY_IN_URL)
@router.get("/groups/{group_id}/items/{item_key}/file", dependencies=NO_KEY_IN_URL)
async def download_file(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: FileReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    """Redirect to the file attached to an item, describing it in the headers.

    Upstream answers with a 302 to S3 and hangs the file's metadata on that
    redirect. The client reads it there and nowhere else, so a 200 with the
    bytes -- however it is labelled -- reaches `processDownload` with nothing
    set and fails with "'data.mtime' not set". altero has no S3, so the
    redirect points back at itself; what matters is that it is a redirect.

    The client also uses the three headers to decide it need not download at
    all: a local file whose modification time matches means it never asks for
    the bytes, which is why they are on the 302 rather than on the response
    carrying them.

    Where it points is the part that has to be a permission rather than a path.
    The client does not follow this redirect -- it reads the headers off it and
    then makes a *second, fresh* request for the location, carrying none of the
    first one's headers -- so whatever authorizes that request has to be in the
    URL. Upstream puts a presigned S3 URL there; altero grants one short-lived
    permission for this one file. See services/storage.authorize_download.
    """
    item = await items_service.get_item(session, library, item_key, permit=access)
    _, fields = await storage.stored_file(item, _storage_root(request))

    # The permission names the stored bytes, so it cannot be spent on others.
    assert item.registered_md5 is not None
    permission = await storage.authorize_download(session, library, item, item.registered_md5)
    await session.commit()

    # Only digits reach a header: a value stored before writes were held to an
    # integer could otherwise stop the file being served at all.
    mtime = fields.get("mtime") or "0"
    return Response(
        status_code=302,
        headers={
            "Location": f"{base_url}/storage/download/{permission.key}",
            "Zotero-File-Modification-Time": mtime if mtime.isdigit() else "0",
            "Zotero-File-MD5": fields["md5"],
            "Zotero-File-Compressed": "Yes" if item.registered_zip else "No",
            # The location is a credential, so no shared cache may keep it and
            # hand it to the next caller asking for this file.
            "Cache-Control": "no-store",
        },
    )


@router.get("/users/{user_id}/items/{item_key}/file/content", dependencies=NO_KEY_IN_URL)
@router.get("/groups/{group_id}/items/{item_key}/file/content", dependencies=NO_KEY_IN_URL)
async def download_file_content(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: FileReadableLibraryDep,
    access: AccessDep,
) -> Response:
    """Return the bytes of the file attached to an item, behind an API key.

    Not where the redirect lands -- that is `/storage/download/<key>`, which
    the client can reach without a header. This is the same bytes for a caller
    that has a key and would rather ask for them directly, which is every
    caller that is not the desktop client's file sync.
    """
    item = await items_service.get_item(session, library, item_key, permit=access)
    return await _file_response(item, _storage_root(request))


@router.get("/storage/download/{download_key}")
async def send_download(download_key: str, request: Request, session: SessionDep) -> Response:
    """Return the bytes the redirect granted permission for.

    This stands in for the presigned S3 URL upstream hands out, and the
    permission is the credential: it was issued to a request that had already
    proved it may read the library. No API key is taken here, and none is
    accepted -- the same shape as `/storage/upload/<key>` in the other
    direction.

    The digest is checked against the one the redirect promised, so a
    permission granted for one file cannot be spent on whatever replaced it.
    """
    permission = await storage.open_download(session, download_key)

    item = await session.get(Item, permission.item_id)
    if item is None:
        raise NotFoundError("File not found")

    return await _file_response(item, _storage_root(request), expected_md5=permission.md5)


@router.get("/users/{user_id}/items/{item_key}/file/view", dependencies=NO_KEY_IN_URL)
@router.get("/groups/{group_id}/items/{item_key}/file/view", dependencies=NO_KEY_IN_URL)
async def view_file(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: FileReadableLibraryDep,
    access: AccessDep,
) -> Response:
    """Return the file for display rather than download."""
    item = await items_service.get_item(session, library, item_key, permit=access)
    return await attachment_response(item, _storage_root(request))
