"""Helpers for tests with an isolated, authenticated panel."""
import accounts

LOGIN = "Admin"
PASSWORD = "isolated-panel-test-2026"


def cookie(desk,port):
    auth=desk.accounts
    user=auth.authenticate(LOGIN,PASSWORD) if auth.ready() else auth.setup(LOGIN,PASSWORD)
    return "dispatcher_"+str(port)+"="+auth.create_session(user)


def sign_in(page,url):
    state=page.request.get(url+"/api/auth").json()
    path="setup" if state["setup"] else "login"
    response=page.request.post(url+"/api/auth/"+path,data=dict(login=LOGIN,password=PASSWORD))
    assert response.ok, response.status
