import asyncio
import unittest
import warnings
from io import BytesIO
from types import SimpleNamespace
from typing import cast

from faker import Faker

from miniopy_async import Minio
from miniopy_async.deleteobjects import DeleteObject

fake = Faker()


class Test(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        warnings.simplefilter("ignore", ResourceWarning)
        cls.client = Minio(
            "play.min.io",
            access_key="Q3AM3UQ867SPQQA43P2F",
            secret_key="zuf+tfteSlswRu7BJ86wekitnifILbZam1KYY3TG",
            secure=True,  # http for False, https for True
        )
        cls.bucket_name = "miniopy-async"
        cls.test_file_name = "testfile"

        async def create_bucket():
            await cls.create_bucket()
            await cls.client.close_session()

        asyncio.run(create_bucket())

    async def asyncSetUp(self):
        self.client._ensure_session()  # pyright: ignore[reportPrivateUsage]

    async def asyncTearDown(self):
        await self.client.close_session()
        await asyncio.sleep(5)

    @classmethod
    def tearDownClass(cls):
        async def remove_bucket():
            cls.client._ensure_session()  # pyright: ignore[reportPrivateUsage]
            await cls.remove_bucket()
            await cls.client.close_session()

        asyncio.run(remove_bucket())

    @classmethod
    async def create_bucket(cls):
        if not await cls.client.bucket_exists(cls.bucket_name):
            await cls.client.make_bucket(cls.bucket_name)

    @classmethod
    async def remove_bucket(cls):
        if await cls.client.bucket_exists(cls.bucket_name):
            objects = await cls.client.list_objects(
                cls.bucket_name, include_version=True
            )
            await cls.client.remove_objects(
                cls.bucket_name,
                [
                    DeleteObject(cast(str, obj.object_name), obj.version_id)
                    for obj in objects
                ],
            )
            await cls.client.remove_bucket(cls.bucket_name)

    async def recreate_bucket(self):
        await self.remove_bucket()
        await self.create_bucket()

    async def put_test_file(
        self,
        filename: str | None = None,
        content: bytes = fake.binary(5 * 1024 * 1024),
    ):
        test_content = BytesIO(content)
        await self.client.put_object(
            self.bucket_name,
            filename if filename else self.test_file_name,
            test_content,
            length=test_content.getbuffer().nbytes,
        )

    async def test_unsafe_object_name(self):
        # https://github.com/hlf20010508/miniopy-async/issues/52
        object_name = "sales&marketing.csv"
        content = b"hello"

        await self.put_test_file(filename=object_name, content=content)

        stat = await self.client.stat_object(self.bucket_name, object_name)
        self.assertEqual(stat.bucket_name, self.bucket_name)
        self.assertEqual(stat.object_name, object_name)


class PutObjectUnknownLengthTest(unittest.IsolatedAsyncioTestCase):
    """put_object() with length=-1 against stubbed requests; no server needed."""

    part_size = 5 * 1024 * 1024

    def setUp(self):
        self.client = Minio(
            "localhost:9000", access_key="minio", secret_key="minio123", secure=False
        )
        self.calls: list[tuple] = []

        async def put_object(bucket_name, object_name, data, headers, query_params=None):
            self.calls.append(("put", len(data)))
            return "single"

        async def create_multipart_upload(bucket_name, object_name, headers):
            self.calls.append(("create",))
            return "upload-id"

        async def upload_part(
            bucket_name, object_name, data, headers, upload_id, part_number, semaphore=None
        ):
            self.calls.append(("part", part_number, len(data)))
            return f"etag-{part_number}"

        async def complete_multipart_upload(bucket_name, object_name, upload_id, parts):
            self.calls.append(("complete", upload_id, [p.part_number for p in parts]))
            return SimpleNamespace(
                bucket_name=bucket_name,
                object_name=object_name,
                version_id=None,
                etag="etag",
                http_headers={},
                location=None,
            )

        async def abort_multipart_upload(bucket_name, object_name, upload_id):
            self.calls.append(("abort", upload_id))

        self.client._put_object = put_object
        self.client._create_multipart_upload = create_multipart_upload
        self.client._upload_part = upload_part
        self.client._complete_multipart_upload = complete_multipart_upload
        self.client._abort_multipart_upload = abort_multipart_upload

    async def put(self, size: int, num_parallel_uploads: int):
        return await self.client.put_object(
            "bucket",
            "object",
            BytesIO(b"x" * size),
            -1,
            part_size=self.part_size,
            num_parallel_uploads=num_parallel_uploads,
        )

    async def test_empty_stream_uploads_an_empty_object(self):
        for num_parallel_uploads in (1, 3):
            self.calls.clear()
            result = await self.put(0, num_parallel_uploads)
            self.assertEqual(result, "single")
            self.assertEqual(self.calls, [("put", 0)])

    async def test_stream_ending_on_a_part_boundary(self):
        for parts in (1, 2):
            for num_parallel_uploads in (1, 3):
                self.calls.clear()
                await self.put(parts * self.part_size, num_parallel_uploads)
                numbers = list(range(1, parts + 1))
                self.assertEqual(
                    self.calls,
                    [("create",)]
                    + [("part", n, self.part_size) for n in numbers]
                    + [("complete", "upload-id", numbers)],
                )


if __name__ == "__main__":
    unittest.main()
