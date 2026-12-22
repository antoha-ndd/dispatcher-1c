import unittest
from uuid import UUID, uuid4

import com_bridge
import mcp_data as data


class MCPDataTests(unittest.TestCase):
    def test_document_commands(self):
        args = dict(source="Документ.Тест", confirm=True)
        result = data.options(data.CREATE, dict(args, fields={"Номер":"1"}))
        self.assertTrue(result["create"])
        doc = dict(args, item_id=result["item_id"])
        self.assertFalse(data.options(data.UPDATE, dict(doc, tables={"Строки":[]}))["create"])
        self.assertEqual(data.options(data.POST, doc)["posting_mode"], "non_operational")
        self.assertEqual(data.options(data.POST, dict(doc, posting_mode="operational"))["posting_mode"], "operational")
        self.assertEqual(data.options(data.UNPOST, doc), dict(source=doc["source"], item_id=doc["item_id"]))
        section = data.options(data.TABLE, dict(doc, table="Строки", rows=[]))
        self.assertEqual(section["tables"], [{"name":"Строки","rows":[]}])
        self.assertFalse(section["create"])
        for tool, invalid in [
            (data.CREATE, dict(args, source="Справочник.Тест", fields={"Код":"1"})),
            (data.UPDATE, dict(args, fields={"Номер":"2"})),
            (data.UPDATE, doc),
            (data.POST, dict(doc, posting_mode="")),
            (data.UNPOST, dict(doc, item_id=str(UUID(int=0)))),
            (data.TABLE, dict(doc, table="Объект.Строки", rows=[])),
            (data.TABLE, dict(doc, table="Строки", rows=[{}])),
        ]:
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                data.options(tool, invalid)

    def test_create_and_update(self):
        for kind in data.OBJECTS:
            args = dict(source=kind + ".Тест", create=True, confirm=True,
                        fields={"Дата":{"date":"2026-12-18"}}, tables={"Строки":[{"Кол":1.5}]})
            result = data.options(data.OBJECT, args)
            self.assertEqual(UUID(result["item_id"]).version, 4)
            self.assertEqual(result["fields"][0]["value"], {"date":"2026-12-18T00:00:00"})
            self.assertEqual(result["tables"][0]["rows"], [{"fields":[{"name":"Кол","value":1.5}]}])
            update = data.options(data.OBJECT, dict(args, create=False, item_id=result["item_id"]))
            self.assertEqual(update, dict(result, create=False))
        for invalid in (
            dict(create=False), dict(create=1), dict(item_id=str(UUID(int=0))), dict(item_id=None),
            dict(source="Перечисление.Цвет"), dict(source="Документ.Тест.Строки"), dict(folder=True),
            dict(fields={"Код":"A","код":"B"}), dict(fields={"A.B":1}), dict(tables={"Строки":[{}]}),
            dict(tables={"Строки":[],"строки":[]}), dict(tables={"Строки":[{"A":1}]*1001}),
        ):
            with self.subTest(invalid=list(invalid)), self.assertRaises(ValueError):
                data.options(data.OBJECT, args | invalid)

    def test_values(self):
        for value in (True, False, 0, "текст", {"types":"Строка,Число"}, {"uuid":str(uuid4())},
                      {"ref":"Справочник.Имя","id":str(UUID(int=0))}, {"system":"AccountingRecordType.Debit"}):
            self.assertEqual(data.typed_value(value), value)
        self.assertEqual(data.typed_value({"enum":"Перечисление.Цвет.Синий"}),
                         {"enum":"Перечисление.Цвет", "member":"Синий"})
        for invalid in (None, float("inf"), 2**53, [], {}, {"ref":"Справочник.Тест"},
                        {"date":"2026-02-29"}, {"date":"2026-01-01","type":1}, {"system":"Metadata.Name"},
                        {"enum":"Перечисление.Тест"}, {"types":"Число()"}, {"uuid":1},
                        {"ref":"РегистрСведений.Тест","id":str(uuid4())}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                data.typed_value(invalid)

    def test_replace_requires_one_recorder(self):
        doc = dict(ref="Документ.Тест", id=str(uuid4()))
        for kind in data.REGISTERS:
            args = dict(source=kind+".Данные", confirm=True, rows=[dict(Сумма=1)])
            for mode in ("append","replace"):
                result = data.options(data.RECORDS, dict(args, mode=mode, recorder=doc))
                self.assertEqual(result["recorder"], doc)
            with self.assertRaises(ValueError):
                data.options(data.RECORDS, dict(args, mode="replace"))
            if kind != "РегистрСведений":
                with self.assertRaises(ValueError):
                    data.options(data.RECORDS, args)
        args["source"] = "РегистрСведений.Тест"
        self.assertEqual(data.options(data.RECORDS, args)["mode"], "append")
        for invalid in (dict(mode="upsert", rows=args["rows"]*2), dict(mode="upsert", recorder=doc),
                        dict(rows=[]), dict(recorder=dict(doc, id=str(UUID(int=0)))),
                        dict(recorder=dict(doc, ref="Справочник.Тест")), dict(recalculation="Итог")):
            with self.assertRaises(ValueError):
                data.options(data.RECORDS, args | invalid)

    def test_interrupted_mutations_are_uncertain(self):
        for name in data.SPECS:
            with self.assertRaises(com_bridge.OutcomeUnknown):
                com_bridge._failed("mcp_" + name, b"DISPATCHER_COM_WRITE\r\n", "timeout")
