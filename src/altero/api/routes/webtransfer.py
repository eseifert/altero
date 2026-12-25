"""Taking a whole library out of the browser, and putting one back.

The rest of ``/web`` reads libraries and writes only to the account. This is the
one place where the browser writes to a library, and it does so wholesale: a
restore replaces everything the target library holds. So both ends are narrow.

Exporting is offered to whoever administers the library -- its owner for a
personal one, an administrator for a group. Restoring is the owner's alone,
because it destroys what was there, which is the same reason deleting a group
is; and it asks for the account password again, because a session cookie is
what somebody who borrowed an unlocked laptop already has.

The target library is decided here, from who is signed in, and passed to
:func:`altero.services.transfer.import_library` as ``into``. The manifest in
the uploaded file names a library too, and it is *not* what decides: an archive
naming ``user/2`` would otherwise be restored over user 2's library by anyone
who could upload it.
"""

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import FileResponse, Response

from altero.api.deps import PathId, SessionDep
from altero.api.jsonbody import JsonRoute
from altero.api.jsonresponse import JSONResponse
from altero.api.local_auth import SsoOnlyDep
from altero.api.routes.web import SESSION_COOKIE, AuthenticatedDep, CsrfDep, CurrentUserDep
from altero.errors import ForbiddenError, InvalidInputError, NotFoundError
from altero.models import Library, LibraryType, User
from altero.services import account, auth, groups, transfer, websessions

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/web", tags=["web"], route_class=JsonRoute)

#: Read from the upload a megabyte at a time rather than in one string. An
#: archive carries every attachment in the library, so its size is the size of
#: somebody's PDFs and not something to hold in memory.
CHUNK = 1 << 20

#: The most a form field beside the archive may hold: a password and a flag.
FIELD_BYTES = 64 * 1024


async def _library_or_404(session: SessionDep, library_id: int, user: User) -> Library:
    """Return the library, or the same 404 for one ``user`` may not know of."""
    library = await session.get(Library, library_id)
    if library is None or not (await auth.user_access(session, library, user.id)).read:
        raise NotFoundError("No such library")
    return library


async def _may_export(session: SessionDep, library: Library, user: User) -> None:
    """Allow the owner of a personal library, or a group's administrators.

    An archive holds more than the interface shows: every version, the deletion
    log, and the attachment bytes. A member who can read the library can read
    all of it item by item, so this is not secrecy -- it is that handing out the
    library as one file is an administrator's act.
    """
    if library.type is LibraryType.USER:
        if library.owner_id != user.id:
            raise ForbiddenError("That is not your library")
        return
    await groups.require_admin(session, library, user.id)


async def _may_import(session: SessionDep, library: Library, user: User) -> None:
    """Allow the owner, and nobody else.

    Restoring replaces everything in the library and there is no trash around
    one, exactly as with deleting a group -- so it is held to the same person.
    """
    if library.type is LibraryType.USER:
        if library.owner_id != user.id:
            raise ForbiddenError("That is not your library")
        return
    await groups.require_owner(session, library, user.id)


@router.get("/libraries/{library_id}/archive")
async def download_archive(
    request: Request, session: SessionDep, user: CurrentUserDep, library_id: PathId
) -> Response:
    """Write the library to an archive and send it.

    Built on disk and streamed from there rather than assembled in memory: with
    the attachments in it, an archive is as large as the library. The temporary
    copy is removed once the response has been sent, whether or not the browser
    stayed to the end of it.
    """
    library = await _library_or_404(session, library_id, user)
    await _may_export(session, library, user)

    workspace = Path(tempfile.mkdtemp(prefix="altero-export-"))
    name = f"altero-{library.type.value}-{library.owner_id}.zip"
    try:
        written = await transfer.export_library(
            session,
            library_type=library.type,
            owner_id=library.owner_id,
            storage_root=Path(request.app.state.settings.storage_path),
            destination=workspace / name,
        )
    except BaseException:
        shutil.rmtree(workspace, ignore_errors=True)
        raise

    return FileResponse(
        written,
        media_type="application/zip",
        filename=name,
        background=BackgroundTask(shutil.rmtree, workspace, ignore_errors=True),
    )


@router.post("/libraries/{library_id}/archive")
async def restore_archive(
    sso_only: SsoOnlyDep,
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    library_id: PathId,
    _csrf: CsrfDep,
) -> Response:
    """Restore an uploaded archive into this library.

    ``replace`` is the difference between filling an empty library and throwing
    away what is in one. Without it a library with anything in it is refused,
    rather than merged: two libraries in one set of keys is not something a
    client could be asked to make sense of.

    The form is read here rather than declared as parameters, which FastAPI
    reads -- spooling the archive to disk -- before it checks the session. An
    archive holds a whole library and has no limit of its own, so only a
    signed-in account that may restore into this library gets that far.
    """
    library = await _library_or_404(session, library_id, user)
    await _may_import(session, library, user)

    async def confirm() -> None:
        """Ask again, once the archive is here, whether this is still allowed."""
        token = request.cookies.get(SESSION_COOKIE)
        if await websessions.lookup(session, token) is None:
            raise ForbiddenError("You are no longer signed in")
        await _may_import(session, library, user)

    # An archive arrives as slowly as its sender likes, and there are only so
    # many connections to hold while it does.
    await session.commit()

    workspace = Path(tempfile.mkdtemp(prefix="altero-import-"))
    try:
        uploaded = workspace / "archive.zip"
        async with request.form(max_files=1, max_fields=4, max_part_size=FIELD_BYTES) as form:
            archive = form.get("archive")
            if not isinstance(archive, UploadFile):
                raise InvalidInputError("No archive provided")
            password = form.get("currentPassword")
            current_password = password if isinstance(password, str) else None
            replace = str(form.get("replace", "")).lower() in ("true", "1", "on", "yes")
            await confirm()
            await account.require_proof(
                session, user, record, password=current_password, sso_only=sso_only
            )
            with uploaded.open("wb") as sink:
                while chunk := await archive.read(CHUNK):
                    sink.write(chunk)

        # In a thread, as an archive's directory is as long as its maker likes.
        manifest = await asyncio.to_thread(
            transfer.read_manifest, uploaded, directory_limit=transfer.DIRECTORY_LIMIT
        )
        try:
            restored = await transfer.import_library(
                session,
                archive=uploaded,
                storage_root=Path(request.app.state.settings.storage_path),
                replace=replace,
                into=library,
                # The file came from a browser, so what it unpacks to is held to
                # what an upload from one could have been.
                file_limit=request.app.state.settings.max_upload_bytes,
                document_limit=request.app.state.settings.restore_document_mb * 1024 * 1024,
                documents_limit=request.app.state.settings.restore_documents_mb * 1024 * 1024,
                confirm=confirm,
            )
        except (KeyError, TypeError, ValueError) as error:
            # A record missing what an export writes, or holding the wrong kind
            # of value: the file is at fault, so the answer is a 400 -- with the
            # cause logged, in case it is this server's own archive.
            logger.info("Refused a malformed archive for library %s", library.id, exc_info=True)
            raise InvalidInputError("That archive's records are malformed") from error
    finally:
        shutil.rmtree(workspace, ignore_errors=True)

    return JSONResponse(
        {
            "library": {
                "id": restored.id,
                "type": restored.type.value,
                "ownerId": restored.owner_id,
                "name": restored.name,
                "version": restored.version,
            },
            # What the file said it held, so the interface can say what it just
            # did rather than only that it worked. Taken from the manifest read
            # before the restore, which is the same thing that was written.
            "counts": manifest.get("counts", {}),
            # Where the archive came from. Usually the same library; it need not
            # be, and somebody who has just restored a group into their personal
            # library should be told so rather than left to find out.
            "source": {
                "type": manifest["library"].get("type", ""),
                "ownerId": manifest["library"].get("id"),
                "name": manifest.get("name", ""),
            },
        }
    )
