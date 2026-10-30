import asyncio
import posixpath
from typing import Callable, List, TypeVar
from urllib.parse import quote

import paramiko
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.context import require_node
from app.models import (
    FileDeleteRequest,
    FileListing,
    FileNodeInfo,
    FilePathRequest,
    FilePreview,
    FileRenameRequest,
    FileRootAccessRequest,
    FileTransfer,
    FileTransferRequest,
)
from app.services import files as svc

router = APIRouter(prefix="/api/files", tags=["Files"])

T = TypeVar("T")


def _http_error(e: BaseException) -> HTTPException:
    if isinstance(e, svc.FileError):
        return HTTPException(status_code=e.status_code, detail=e.detail)
    name = getattr(e, "filename", None)
    where = f": {name}" if name else ""
    if isinstance(e, FileNotFoundError):
        return HTTPException(status_code=404, detail=f"Not found{where}")
    if isinstance(e, PermissionError):
        return HTTPException(status_code=403, detail=f"Permission denied{where}. Try root access on Linux nodes.")
    if isinstance(e, FileExistsError):
        return HTTPException(status_code=409, detail=f"{e.strerror or 'Already exists'}{where}")
    if isinstance(e, (NotADirectoryError, IsADirectoryError)):
        return HTTPException(status_code=400, detail=f"{e.strerror}{where}")
    if isinstance(e, OSError):
        return HTTPException(status_code=400, detail=f"{e.strerror or e}{where}")
    return HTTPException(status_code=502, detail=f"Connection problem: {e}")


async def _call(fn: Callable[..., T], *args) -> T:
    try:
        return await asyncio.to_thread(fn, *args)
    except (svc.FileError, OSError, paramiko.SSHException, EOFError) as e:
        raise _http_error(e) from e


def _attachment(name: str) -> str:
    fallback = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name) or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name)}"


@router.get("/nodes/{node_id}", response_model=FileNodeInfo)
async def node_info(node_id: str):
    return await _call(svc.node_info, await require_node(node_id))


@router.get("/nodes/{node_id}/list", response_model=FileListing)
async def list_dir(node_id: str, path: str = ".", as_root: bool = False):
    return await _call(svc.list_dir, await require_node(node_id), path, as_root)


@router.get("/nodes/{node_id}/preview", response_model=FilePreview)
async def preview(node_id: str, path: str, as_root: bool = False):
    return await _call(svc.preview, await require_node(node_id), path, as_root)


@router.get("/nodes/{node_id}/download")
async def download(node_id: str, path: str, as_root: bool = False):
    """A file as-is, or a folder as a zip. Always an attachment, never rendered by the browser."""
    node = await require_node(node_id)
    path, st = await _call(svc.download_target, node, path, as_root)
    name = posixpath.basename(path.rstrip("/")).rstrip(":") or "files"
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    if st.kind == "dir":
        headers["Content-Disposition"] = _attachment(f"{name}.zip")
        return StreamingResponse(svc.iter_zip(node, path, as_root), media_type="application/zip", headers=headers)
    headers["Content-Disposition"] = _attachment(name)
    headers["Content-Length"] = str(st.size)
    return StreamingResponse(svc.iter_file(node, path, as_root), media_type="application/octet-stream",
                             headers=headers)


@router.put("/nodes/{node_id}/upload")
async def upload(node_id: str, request: Request, path: str, overwrite: bool = False, mkdirs: bool = False,
                 as_root: bool = False):
    """Writes the request body to ``path``. The file appears under its name only once complete."""
    node = await require_node(node_id)
    up = await _call(svc.begin_upload, node, path, overwrite, mkdirs, as_root)
    size = 0
    try:
        buffer = bytearray()
        async for chunk in request.stream():
            buffer += chunk
            if len(buffer) >= svc.CHUNK:
                size += len(buffer)
                await asyncio.to_thread(up.handle.write, bytes(buffer))
                buffer.clear()
        if buffer:
            size += len(buffer)
            await asyncio.to_thread(up.handle.write, bytes(buffer))
    except BaseException as e:
        await asyncio.to_thread(svc.abort_upload, up)
        if isinstance(e, (OSError, paramiko.SSHException, EOFError)):
            raise _http_error(e) from e
        raise
    try:
        await asyncio.to_thread(svc.finish_upload, up)
    except (OSError, paramiko.SSHException, EOFError) as e:
        await asyncio.to_thread(svc._quietly, up.fs.remove, up.part)
        raise _http_error(e) from e
    return {"path": up.path, "size": size}


@router.post("/nodes/{node_id}/mkdir")
async def make_dir(node_id: str, req: FilePathRequest):
    return {"path": await _call(svc.make_dir, await require_node(node_id), req.path, req.as_root)}


@router.post("/nodes/{node_id}/rename")
async def rename(node_id: str, req: FileRenameRequest):
    node = await require_node(node_id)
    return {"path": await _call(svc.rename, node, req.source, req.destination, req.as_root)}


@router.post("/nodes/{node_id}/delete")
async def delete(node_id: str, req: FileDeleteRequest):
    return {"removed": await _call(svc.delete, await require_node(node_id), req.paths, req.as_root)}


@router.post("/nodes/{node_id}/root-access", response_model=FileNodeInfo)
async def enable_root(node_id: str, req: FileRootAccessRequest):
    node = await require_node(node_id)
    await _call(svc.enable_root, node, req.sudo_password)
    return await _call(svc.node_info, node)


@router.delete("/nodes/{node_id}/root-access", response_model=FileNodeInfo)
async def disable_root(node_id: str):
    node = await require_node(node_id)
    await _call(svc.disable_root, node)
    svc.clear_pool()
    return await _call(svc.node_info, node)


@router.get("/transfers", response_model=List[FileTransfer])
async def transfers():
    return svc.list_transfers()


@router.post("/transfers", response_model=FileTransfer)
async def start_transfer(req: FileTransferRequest):
    src = await require_node(req.src_node_id)
    dst = await require_node(req.dst_node_id)
    try:
        return svc.start_transfer(req, src, dst)
    except svc.FileError as e:
        raise _http_error(e) from e


@router.post("/transfers/{transfer_id}/cancel")
async def cancel_transfer(transfer_id: str):
    if not svc.get_transfer(transfer_id):
        raise HTTPException(status_code=404, detail="Transfer not found")
    return {"cancelled": svc.cancel_transfer(transfer_id)}


@router.post("/transfers/{transfer_id}/retry", response_model=FileTransfer)
async def retry_transfer(transfer_id: str):
    """Runs a finished transfer again. Files already copied are skipped."""
    active = svc.get_transfer(transfer_id)
    if not active:
        raise HTTPException(status_code=404, detail="Transfer not found")
    if active.transfer.status in ("scanning", "running"):
        raise HTTPException(status_code=409, detail="That transfer is still running")
    return await start_transfer(svc.retry_request(active.transfer))


@router.delete("/transfers")
async def clear_transfers():
    svc.clear_finished()
    return {"message": "Cleared finished transfers"}
