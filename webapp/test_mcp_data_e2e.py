"""Run explicitly with Python and the path to 1cv8.exe. Uses only a temporary file base."""
from pathlib import Path
import json
import sys
import tempfile
import uuid
from xml.dom import minidom

from app import Desk
import engine
import mcp_access
import mcp_data
import mcp_server
from test_platform_e2e import create_database


def install(root, base, platform):
    source = root / "source"
    source.mkdir()
    engine.designer(base, platform, ["/DumpConfigToFiles", source], root, "probe-dump", timeout=60)
    conf = source / "Configuration.xml"
    doc = minidom.parse(str(conf))
    attrs = " ".join(f'{key}="{doc.documentElement.getAttribute(key)}"' for key in doc.documentElement.attributes.keys())

    def generated(kind, name, types):
        return "".join(f'<xr:GeneratedType name="{kind}{k}.{name}" category="{k}">'
                       f'<xr:TypeId>{uuid.uuid4()}</xr:TypeId><xr:ValueId>{uuid.uuid4()}</xr:ValueId>'
                       '</xr:GeneratedType>' for k in types.split())

    objects = "Object Ref Selection List Manager"
    registers = "Record RecordSet RecordKey Selection List Manager"

    def obj(kind, name, props="", children="", types=objects):
        child = doc.createElement(kind)
        child.appendChild(doc.createTextNode(name))
        doc.getElementsByTagName("ChildObjects")[0].appendChild(child)
        folder = source / (kind.replace("ChartOf","ChartsOf") if kind.startswith("ChartOf")
                           else kind + ("es" if kind == "BusinessProcess" else "s"))
        folder.mkdir(exist_ok=True)
        internal = generated(kind, name, types)
        if kind == "ExchangePlan":
            internal += f'<xr:ThisNode>{uuid.uuid4()}</xr:ThisNode>'
        sub = f'<ChildObjects>{children}</ChildObjects>' if kind != "Constant" else ""
        (folder / (name+".xml")).write_text(
            f'<MetaDataObject {attrs}><{kind} uuid="{uuid.uuid4()}"><InternalInfo>{internal}</InternalInfo>'
            f'<Properties><Name>{name}</Name><Synonym/><Comment/>{props}</Properties>{sub}</{kind}></MetaDataObject>',
            encoding="utf-8")

    def field(kind, name, t):
        fmt = ('<v8:NumberQualifiers><v8:Digits>15</v8:Digits><v8:FractionDigits>2</v8:FractionDigits>'
               '<v8:AllowedSign>Any</v8:AllowedSign></v8:NumberQualifiers>') if t == 'xs:decimal' else ''
        return (f'<{kind} uuid="{uuid.uuid4()}"><Properties><Name>{name}</Name>'
                f'<Type><v8:Type>{t}</v8:Type>{fmt}</Type></Properties></{kind}>')

    def link(name):
        return f'<xr:Item xsi:type="xr:MDObjectRef">{name}</xr:Item>'

    common = '<DescriptionLength>100</DescriptionLength><CodeLength>9</CodeLength>'
    string = '<Type><v8:Type>xs:string</v8:Type></Type>'
    obj('Catalog', 'Probe', common + '<CodeType>String</CodeType><Hierarchical>true</Hierarchical>'
        '<HierarchyType>HierarchyFoldersAndItems</HierarchyType>', field('Attribute','Flag','xs:boolean'))
    obj('Constant','TestValue',string,types='Manager ValueManager ValueKey')
    obj('Enum','Colors',children=f'<EnumValue uuid="{uuid.uuid4()}"><Properties><Name>Blue</Name></Properties></EnumValue>',
        types='Ref List Manager')
    gen = generated('Document','OrderTest.Lines','TabularSection TabularSectionRow')
    rows = (f'<TabularSection uuid="{uuid.uuid4()}"><InternalInfo>{gen}</InternalInfo>'
            '<Properties><Name>Lines</Name></Properties><ChildObjects>' + field('Attribute','Note','xs:string')
            + '</ChildObjects></TabularSection>')
    links = ''.join(map(link, ['AccumulationRegister.Balance','AccountingRegister.Ledger','CalculationRegister.Pay']))
    obj('Document','OrderTest','<NumberLength>9</NumberLength><NumberType>String</NumberType>'
        f'<Posting>Allow</Posting><RegisterRecords>{links}</RegisterRecords>', field('Attribute','Client','cfg:CatalogRef.Probe')
        + field('Attribute','Color','cfg:EnumRef.Colors') + rows)
    module = source / "Documents/OrderTest/Ext/ObjectModule.bsl"
    module.parent.mkdir(parents=True)
    module.write_text("""Процедура ОбработкаПроведения(Отказ, РежимПроведения)
    Движения.Balance.Записывать = Истина;
    СтрокаДвижения = Движения.Balance.Добавить();
    СтрокаДвижения.ВидДвижения = ВидДвиженияНакопления.Приход;
    СтрокаДвижения.Период = Дата;
    СтрокаДвижения.Client = Client;
    СтрокаДвижения.Amount = 17;
КонецПроцедуры
""", encoding="utf-8-sig")
    obj('InformationRegister','Details','<WriteMode>Independent</WriteMode>',
        field('Dimension','Client','cfg:CatalogRef.Probe') + field('Resource','Note','xs:string'),
        registers + ' RecordManager')
    obj('ChartOfCharacteristicTypes','Characteristics',common + string,types=objects + ' Characteristic')
    obj('ChartOfCalculationTypes','CalcTypes',common +
        '<DependenceOnCalculationTypes>OnRegistrationPeriod</DependenceOnCalculationTypes>'
        '<BaseCalculationTypes>' + link('ChartOfCalculationTypes.CalcTypes') + '</BaseCalculationTypes>',
        types=objects + ' DisplacingCalculationTypes BaseCalculationTypes LeadingCalculationTypes'
                        ' DisplacingCalculationTypesRow BaseCalculationTypesRow LeadingCalculationTypesRow')
    obj('ChartOfAccounts','Plan',common + '<CodeMask>@@@</CodeMask>',types=objects + ' ExtDimensionTypes ExtDimensionTypesRow')
    obj('ExchangePlan','Nodes',common)
    obj('Task','ToDo','<NumberLength>9</NumberLength><DescriptionLength>100</DescriptionLength>')
    obj('BusinessProcess','ProcessTest','<NumberLength>9</NumberLength><Task>Task.ToDo</Task>',types=objects + ' RoutePointRef')
    obj('AccumulationRegister','Balance','<RegisterType>Balance</RegisterType>',
        field('Dimension','Client','cfg:CatalogRef.Probe') + field('Resource','Amount','xs:decimal'), registers)
    obj('AccountingRegister','Ledger','<ChartOfAccounts>ChartOfAccounts.Plan</ChartOfAccounts>'
        '<Correspondence>false</Correspondence>',field('Resource','Amount','xs:decimal'),registers + ' ExtDimensions')
    rcgen = generated('Recalculation','Pay.Recheck','Record RecordSet Manager')
    path = source / 'CalculationRegisters/Pay/Recalculations'
    path.mkdir(parents=True)
    (path/'Recheck.xml').write_text(
        f'<MetaDataObject {attrs}><Recalculation uuid="{uuid.uuid4()}"><InternalInfo>{rcgen}</InternalInfo>'
        '<Properties><Name>Recheck</Name></Properties><ChildObjects/></Recalculation></MetaDataObject>', encoding='utf-8')
    obj('CalculationRegister','Pay','<ChartOfCalculationTypes>ChartOfCalculationTypes.CalcTypes</ChartOfCalculationTypes>'
        '<Periodicity>Month</Periodicity>',field('Resource','Amount','xs:decimal') +
        '<Recalculation>Recheck</Recalculation>',registers + ' Recalcs')
    obj('Sequence','Events','<Documents>' + link('Document.OrderTest') + '</Documents>',types='Record RecordSet Manager')
    conf.write_bytes(doc.toxml(encoding='UTF-8'))
    engine.designer(base, platform, ["/LoadConfigFromFiles", source, "/UpdateDBCfg"], root, "probe-load", timeout=90)


def verify(root, platform):
    base = create_database(root, 'base', platform)
    install(root, base, platform)
    desk = Desk(root / 'profile')
    bid = desk.post("/api/bases", dict(name='Test', kind="file", connection=base["connection"], platform=platform))['id']
    token = desk.post('/api/mcp/tokens', dict(owner='Test', grants={bid:['data_write','data_read','config_read']},
                                             tools=[*mcp_data.SPECS,'query_infobase','describe_infobase']))
    with desk.db() as conn:
        access = mcp_access.lookup(conn, mcp_access.token_digest(token['token']))

    def rpc(name, expect_error=False, **args):
        if name in mcp_data.SPECS:
            args['confirm'] = True
        print(name, args.get("source",""), flush=True)
        params = dict(name=name, arguments=dict(base_id=bid, **args))
        status, response = mcp_server.dispatch(desk, {}, dict(jsonrpc='2.0', id=1, method='tools/call', params=params), access)
        assert status == 200 and bool(response['result'].get('isError')) == expect_error, response
        if not expect_error:
            return json.loads(response['result']['content'][0]['text'])

    def create(source, fields, **args):
        result = rpc(mcp_data.OBJECT, source=source, create=True, fields=fields, **args)
        assert result["created"] and result["ok"]
        return dict(ref=source, id=result["item_id"])

    def read(query, **parameters):
        return rpc('query_infobase', query=query, parameters=parameters)["rows"]

    date = dict(date="2026-12-18T10:11:12")
    group = create('Справочник.Probe',dict(Код='001',Наименование="Группа"),folder=True)
    client = create('Справочник.Probe',dict(Код='002',Наименование="Клиент",Родитель=group,Flag=True))
    create('ПланВидовХарактеристик.Characteristics',dict(Код='001',Наименование="Цвет",ТипЗначения=dict(types="Строка")))
    calc = create("ПланВидовРасчета.CalcTypes",dict(Код='001',Наименование="Премия"))
    account = create("ПланСчетов.Plan",dict(Код='001',Наименование="Счёт",Вид=dict(system="AccountType.Active")))
    create("ПланОбмена.Nodes",dict(Код='002',Наименование="Узел"))
    create("БизнесПроцесс.ProcessTest",dict(Дата=date,Номер='001'))
    create("Задача.ToDo",dict(Дата=date,Номер='001',Наименование="Проверка"))
    source = "Документ.OrderTest"
    assert rpc("describe_infobase",source=source)["tables"]["Lines"] == ["Note"]
    new = rpc(mcp_data.CREATE,source=source,fields=dict(Дата=date,Номер="010",Client=client),tables=dict(Lines=[dict(Note="A")]))
    assert new["created"] and not new["posted"]
    document = dict(source=source,item_id=new["item_id"])
    ref = dict(ref=source,id=new["item_id"])
    rpc(mcp_data.UPDATE,**document,fields=dict(Номер="011"))
    rpc(mcp_data.TABLE,**document,table="Lines",rows=[dict(Note="B")])
    state_query = ("ВЫБРАТЬ Ссылка.Номер,Ссылка.Проведен,Note ИЗ Документ.OrderTest.Lines "
                   "ГДЕ Ссылка = &Ссылка")
    assert read(state_query,Ссылка=ref) == [["011",False,"B"]]
    posted = rpc(mcp_data.POST,**document)
    assert posted["posted"] and posted["changed"]
    assert not rpc(mcp_data.POST,**document)["changed"]
    rpc(mcp_data.UPDATE,**document,fields=dict(Номер="012"),expect_error=True)
    rpc(mcp_data.TABLE,**document,table="Lines",rows=[],expect_error=True)
    assert read(state_query,Ссылка=ref) == [["011",True,"B"]]
    movement_query = "ВЫБРАТЬ Amount ИЗ РегистрНакопления.Balance ГДЕ Регистратор = &Док"
    assert read(movement_query,Док=ref) == [[17]]
    undone = rpc(mcp_data.UNPOST,**document)
    assert not undone["posted"] and undone["changed"]
    assert not rpc(mcp_data.UNPOST,**document)["changed"]
    assert read(state_query,Ссылка=ref) == [["011",False,"B"]]
    assert read(movement_query,Док=ref) == []
    rpc(mcp_data.TABLE,**document,table="Lines",rows=[])
    assert read(state_query,Ссылка=ref) == []
    doc = create(source, dict(Дата=date,Номер='001',Client=client,Color=dict(enum="Перечисление.Colors.Blue")),
                 tables=dict(Lines=[dict(Note="A")]))
    key = dict(source=source,item_id=doc['id'])
    rpc(mcp_data.OBJECT,**key,create=True,fields=dict(Номер="002"),expect_error=True)
    rpc(mcp_data.OBJECT,**key,create=False,fields=dict(Номер="002"))
    rpc(mcp_data.OBJECT,**key,create=False,fields=dict(Номер="003"),tables=dict(Lines=[dict(Bad=1)]),expect_error=True)
    assert read("ВЫБРАТЬ Ссылка.Номер,Ссылка.Проведен,Ссылка.Color,Note ИЗ Документ.OrderTest.Lines "
                "ГДЕ Ссылка = &Ссылка", Ссылка=doc) == [["002",False,"Blue","A"]]
    rpc(mcp_data.OBJECT,**key,create=False,tables=dict(Lines=[]))
    assert read("ВЫБРАТЬ * ИЗ Документ.OrderTest.Lines") == []
    rpc(mcp_data.CONSTANT,source='Константа.TestValue',value='OK')
    assert read('ВЫБРАТЬ * ИЗ Константа.TestValue') == [['OK']]
    info = "РегистрСведений.Details"
    rpc(mcp_data.RECORDS,source=info,rows=[dict(Client=client,Note="ABC")])
    rpc(mcp_data.RECORDS,source=info,mode='upsert',rows=[dict(Client=client,Note="DEF")])
    assert read('ВЫБРАТЬ Note ИЗ РегистрСведений.Details') == [['DEF']]
    movement = dict(Период=date,Client=client,ВидДвижения=dict(system="AccumulationRecordType.Receipt"))
    for mode, amount in [('append',12),('replace',15.25)]:
        rpc(mcp_data.RECORDS,source="РегистрНакопления.Balance",recorder=doc,mode=mode,rows=[dict(movement,Amount=amount)])
    assert read('ВЫБРАТЬ Amount ИЗ РегистрНакопления.Balance') == [[15.25]]
    rpc(mcp_data.RECORDS,source="РегистрБухгалтерии.Ledger",recorder=doc,
        rows=[dict(Период=date,Счет=account,Amount=15.25,ВидДвижения=dict(system="AccountingRecordType."+side))
              for side in ['Debit','Credit']])
    assert len(read('ВЫБРАТЬ * ИЗ РегистрБухгалтерии.Ledger')) == 2
    rpc(mcp_data.RECORDS,source="Последовательность.Events",recorder=doc,mode='replace',rows=[dict(Период=date)])
    assert read('ВЫБРАТЬ Регистратор ИЗ Последовательность.Events ГДЕ Регистратор = &Док', Док=doc) == [[doc['id']]]
    rpc(mcp_data.RECORDS,source="РегистрРасчета.Pay",recorder=doc,
        rows=[dict(ПериодРегистрации=date,ВидРасчета=calc,Amount=15.25)])
    rpc(mcp_data.RECORDS,source="РегистрРасчета.Pay",recalculation='Recheck',recorder=doc,mode='replace',
        rows=[dict(ВидРасчета=calc)])
    assert read('ВЫБРАТЬ ВидРасчета ИЗ РегистрРасчета.Pay.Recheck') == [[calc['id']]]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix='dispatcher-mcp-data-') as directory:
        verify(Path(directory), str(Path(sys.argv[1]).resolve(strict=True)))
    print("OK")
