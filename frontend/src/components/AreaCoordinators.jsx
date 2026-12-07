import {useEffect,useMemo,useState} from "react";
import {
  getAreaCoordinatorConfig,saveAreaCoordinator,createAreaCoordinator,
} from "../api";

const format=(n)=>Number(n||0).toLocaleString("es-CO");
const alias={
  EM:"Envase, Sólido y Empaque",
  JB:"Jabonería",
  SO:"Soplado",
  GZ:"Física",
  WF:"Química · Westfalia",
  WZ:"Química · Winterizado",
  AL:"Química · Alfa Laval",
  FR:"Fraccionamiento",
  RA:"Recibo",
  GR:"Graneles",
  SI:"Servicios Industriales · PTAR y Caldera",
};

export default function AreaCoordinators({accessRole="viewer"}) {
  const [data,setData]=useState(null);
  const [draft,setDraft]=useState({});
  const [pending,setPending]=useState({});
  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState("");
  const [filter,setFilter]=useState("");
  const [newName,setNewName]=useState("");
  const [creating,setCreating]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const canEdit=accessRole==="admin";

  async function refresh() {
    const result=await getAreaCoordinatorConfig();
    setData(result);
    setDraft({});
    setPending({});
  }

  useEffect(()=>{
    let active=true;
    setLoading(true);
    getAreaCoordinatorConfig()
      .then(result=>{if(active){setData(result);setDraft({});setPending({});}})
      .catch(err=>{if(active)setError(err.message||"No se pudieron cargar las áreas.");})
      .finally(()=>{if(active)setLoading(false);});
    return()=>{active=false;};
  },[]);

  const areas=useMemo(()=>{
    const search=filter.trim().toLocaleLowerCase("es-CO");
    return (data?.areas||[]).filter(row=>
      !search||[row.area_codigo,row.nombre_area,alias[row.area_codigo]||"",
        row.coordinador||""].some(part=>String(part).toLocaleLowerCase("es-CO").includes(search))
    );
  },[filter,data]);

  function assigned(row) {
    return Object.prototype.hasOwnProperty.call(draft,row.area_codigo)
      ? draft[row.area_codigo] : String(row.coordinador_id||"");
  }

  function edit(row,value) {
    if(!canEdit)return;
    setDraft(previous=>{
      const next={...previous};
      if(value===String(row.coordinador_id||"")) delete next[row.area_codigo];
      else next[row.area_codigo]=value;
      return next;
    });
    setNotice("");
  }

  async function save(row) {
    if(!canEdit)return;
    const current=assigned(row);
    setSaving(row.area_codigo);
    setError("");setNotice("");
    try{
      await saveAreaCoordinator(row.area_codigo,current===""?null:Number(current));
      await refresh();
      setNotice(`Área ${row.nombre_area}: responsable actualizado correctamente.`);
    }catch(e){setError(e.message||"No se guardó el coordinador.");}
    finally{setSaving("");}
  }

  async function addCoordinator() {
    if(!canEdit||!newName.trim())return;
    setCreating(true);
    setError("");setNotice("");
    try{
      const result=await createAreaCoordinator(newName);
      await refresh();
      setNewName("");
      setNotice(`Coordinador ${result.coordinador.nombre} añadido a la lista.`);
    }catch(e){setError(e.message||"No se pudo registrar el coordinador.");}
    finally{setCreating(false);}
  }

  return <div className="v2-stack technician-planning">
    <section className="v2-panel technician-planning-head">
      <div className="v2-section-head">
        <div>
          <span className="v2-kicker">CONFIGURACIÓN · ÁREAS Y RESPONSABLES</span>
          <h3>Coordinadores por área</h3>
          <p>
            Asigna, cambia o quita el responsable de cada área del maestro.
            La programación y el historial de las OT no se modifican:
            la asignación se utiliza para agrupar el Excel semanal.
          </p>
          <p>
            Las áreas sin coordinador quedan en <b>POR DEFINIR</b> en la descarga.
            Un área puede quedar sin responsable y asignarse posteriormente.
          </p>
        </div>
        <span className="v2-kicker">
          {loading?"Cargando...":`${format(data?.areas?.length)} áreas · ${format(data?.sin_asignar)} sin asignar`}
        </span>
      </div>
      {!canEdit&&<p className="v2-warning">Solo el administrador puede modificar coordinadores. Puedes consultar las asignaciones.</p>}
      {error&&<div className="v2-error" role="alert">{error}</div>}
      {notice&&<div className="v2-success" role="status">{notice}</div>}
      <div className="technician-planning-actions" style={{flexWrap:"wrap"}}>
        <label>
          <span>Buscar área o coordinador</span>
          <input aria-label="Buscar área o coordinador" value={filter}
                 onChange={e=>setFilter(e.target.value)} placeholder="Área, código, nombre..."/>
        </label>
        <button type="button" onClick={()=>{setError("");refresh().catch(e=>setError(e.message));}}
                disabled={loading||!!saving}>
          Actualizar listado
        </button>
      </div>
    </section>

    <section className="v2-panel">
      <div className="v2-section-head">
        <div>
          <span className="v2-kicker">MAESTRO DE ÁREAS</span>
          <h3>Asignación de coordinadores</h3>
        </div>
      </div>
      {loading?<p>Cargando las áreas registradas...</p>:
      <div style={{overflowX:"auto"}}>
        <table className="v2-table" style={{width:"100%",minWidth:730}}>
          <thead><tr>
            <th>Código</th><th>Área del software</th><th>Nombre operativo / equivalencias</th>
            <th>Equipos</th><th>Coordinador responsable</th><th>Acción</th>
          </tr></thead>
          <tbody>
            {areas.map(row=><tr key={row.area_codigo}>
              <td><b>{row.area_codigo}</b></td>
              <td>{row.nombre_area}</td>
              <td>{alias[row.area_codigo]||"—"}</td>
              <td>{format(row.activos)}</td>
              <td>
                <select aria-label={`Coordinador de ${row.nombre_area}`}
                  value={assigned(row)}
                  onChange={e=>edit(row,e.target.value)}
                  disabled={!canEdit||!!saving}>
                  <option value="">POR DEFINIR (sin responsable)</option>
                  {(data?.coordinadores||[]).map(c=>
                    <option key={c.id} value={String(c.id)}>{c.nombre}</option>)}
                </select>
              </td>
              <td>
                <button type="button" disabled={!canEdit||!!saving||
                         !Object.prototype.hasOwnProperty.call(draft,row.area_codigo)}
                        onClick={()=>save(row)}>
                  {saving===row.area_codigo?"Guardando...":"Guardar"}
                </button>
              </td>
            </tr>)}
            {!areas.length&&<tr><td colSpan={6}>No se encontraron áreas con ese filtro.</td></tr>}
          </tbody>
        </table>
      </div>}
    </section>
    {canEdit&&<section className="v2-panel">
      <span className="v2-kicker">NUEVO RESPONSABLE</span>
      <h3>Añadir coordinador a la lista</h3>
      <p>Si llega otro coordinador, regístralo aquí y después selecciónalo en las áreas correspondientes.</p>
      <div className="technician-planning-actions" style={{flexWrap:"wrap"}}>
        <input aria-label="Nombre del nuevo coordinador" placeholder="Nombre y apellidos"
          value={newName} onChange={e=>setNewName(e.target.value)}
          maxLength={100}/>
        <button type="button" className="v2-primary"
          disabled={creating||!newName.trim()}
          onClick={addCoordinator}>{creating?"Registrando...":"Añadir coordinador"}</button>
      </div>
    </section>}
  </div>;
}
