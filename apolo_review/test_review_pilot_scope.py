import hashlib
import io
import json
import unittest
from unittest.mock import Mock
from review_api import create_app

class PilotTests(unittest.TestCase):
    def test_scope_and_read_only(self):
        mock=Mock()
        mock.lookup.return_value={"transaction":{"amount":100},"version":"test"}
        app=create_app(mock,lambda _: "test",pilot_record_hash=hashlib.sha256(b"test").hexdigest())
        def call(path, mid):
            data=json.dumps({"gmailMessageId":mid}).encode()
            response=[]
            list(app({"REQUEST_METHOD":"POST","PATH_INFO":path,"CONTENT_TYPE":"application/json",
                      "CONTENT_LENGTH":str(len(data)),"wsgi.input":io.BytesIO(data)},
                      lambda status, headers: response.append(status)))
            return int(response[0].split()[0])
        self.assertEqual(404,call("/v1/transactions:lookup","other"))
        self.assertEqual(403,call("/v1/transactions:review","test"))
        self.assertEqual(200,call("/v1/transactions:lookup","test"))
        mock.review.assert_not_called()
        mock.lookup.assert_called_once_with("test")

if __name__ == "__main__":
    unittest.main()
