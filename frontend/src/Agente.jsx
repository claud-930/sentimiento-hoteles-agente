// Agente de reseñas: enruta la solicitud, clasifica con el modelo y pide aprobación humana antes de publicar.
import React, { useState } from 'react'
import { pedir } from './api'
import { FONDO_CLASE, NOTA, TARJETA } from './comunes'

const EJEMPLOS = [
  'Habitación sucia y personal grosero, no volvería nunca.',
  '¿Cómo respondo a una queja de un huésped?',
  'Analiza la reseña del huésped de ayer',
  '¿Qué clima hace hoy en Santa Cruz?',
]
const BOTON = 'rounded-full px-6 py-2.5 font-menu font-medium transition-colors disabled:cursor-wait disabled:opacity-60'

export default function Agente() {
  const [texto, setTexto] = useState('')
  const [r, setR] = useState(null)            // respuesta de /agente
  const [final, setFinal] = useState(null)    // respuesta de /agente/decision
  const [editando, setEditando] = useState(false)
  const [edicion, setEdicion] = useState('')
  const [ocupado, setOcupado] = useState(false)
  const [error, setError] = useState('')

  async function enviar(evento) {
    evento.preventDefault()
    if (!texto.trim()) { setError('Escribe un mensaje antes de enviar.'); return }
    setOcupado(true); setError(''); setR(null); setFinal(null); setEditando(false)
    try {
      const resp = await pedir('/agente', { metodo: 'POST', cuerpo: { mensaje: texto } })
      setR(resp)
      setEdicion(resp.borrador || '')
    } catch (e) { setError(e.message) }
    finally { setOcupado(false) }
  }

  async function decidir(accion) {
    setOcupado(true); setError('')
    const cuerpo = { id: r.id, accion }
    if (accion === 'editar') cuerpo.texto = edicion
    try { setFinal(await pedir('/agente/decision', { metodo: 'POST', cuerpo })) }
    catch (e) { setError(e.message) }
    finally { setOcupado(false) }
  }

  const pendiente = r?.estado === 'pendiente_aprobacion' && !final
  const clasificacion = r?.clasificacion

  return (
    <>
      <form className={TARJETA} onSubmit={enviar}>
        <label htmlFor="mensaje-agente" className="mb-2 block font-medium text-titulo">Mensaje para el agente</label>
        <textarea id="mensaje-agente" rows={4} maxLength={5000} value={texto}
          placeholder="Pega una reseña de un huésped o haz una pregunta sobre cómo responderla."
          onChange={(e) => setTexto(e.target.value)}
          className="w-full resize-y rounded-md border border-slate-300 p-3 placeholder:text-slate-400 focus:border-acento focus:ring-2 focus:ring-acento/25 focus:outline-none" />
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <span className={NOTA}>Probar con:</span>
          {EJEMPLOS.map((ej) => (
            <button type="button" key={ej} onClick={() => setTexto(ej)}
              className="rounded-full border border-slate-200 bg-fondo-alt px-3 py-1 text-left text-sm text-slate-700 transition-colors hover:border-acento hover:text-acento">{ej}</button>
          ))}
        </div>
        <div className="mt-5">
          <button disabled={ocupado} className={`${BOTON} bg-acento text-white hover:bg-acento-oscuro`}>
            {ocupado ? 'Procesando…' : 'Enviar al agente'}
          </button>
        </div>
        {error && <p role="alert" className="mt-3 text-sm text-negativo">{error}</p>}
      </form>

      {r && (
        <div className={`${TARJETA} mt-6`} aria-live="polite">
          <p className="font-menu text-sm text-slate-600">
            Ruta: <strong className="text-titulo">{r.ruta}</strong> · Estado: <strong className="text-titulo">{r.estado}</strong>
          </p>
          <p className="mt-3 whitespace-pre-line">{r.mensaje}</p>
          {clasificacion?.sentimiento && (
            <p className="mt-3 flex items-center gap-2 text-sm">
              Sentimiento detectado:
              <span className={`rounded-full px-3 py-0.5 font-menu font-medium text-white capitalize ${FONDO_CLASE[clasificacion.sentimiento]}`}>{clasificacion.sentimiento}</span>
              <span className={NOTA}>(confianza {clasificacion.confianza})</span>
            </p>
          )}
        </div>
      )}

      {pendiente && (
        <div className={`${TARJETA} mt-6`}>
          <h3 className="font-titulo text-xl font-bold text-titulo">Borrador de respuesta</h3>
          <p className={`${NOTA} mt-1`}>No se publica hasta que lo apruebes. Revisa que no prometa acciones que el hotel no haya hecho.</p>
          {editando
            ? <textarea value={edicion} rows={7} onChange={(e) => setEdicion(e.target.value)}
                className="mt-4 w-full resize-y rounded-md border border-slate-300 p-3 focus:border-acento focus:ring-2 focus:ring-acento/25 focus:outline-none" />
            : <p className="mt-4 rounded-md bg-fondo-alt p-4 whitespace-pre-line">{r.borrador}</p>}
          <div className="mt-5 flex flex-wrap gap-2">
            <button disabled={ocupado} onClick={() => decidir('aprobar')} className={`${BOTON} bg-acento text-white hover:bg-acento-oscuro`}>Aprobar</button>
            {editando
              ? <button disabled={ocupado || !edicion.trim()} onClick={() => decidir('editar')} className={`${BOTON} border border-acento text-acento hover:bg-acento/5`}>Guardar edición y publicar</button>
              : <button disabled={ocupado} onClick={() => setEditando(true)} className={`${BOTON} border border-slate-300 text-slate-600 hover:border-acento hover:text-acento`}>Editar</button>}
            <button disabled={ocupado} onClick={() => decidir('rechazar')} className={`${BOTON} border border-slate-300 text-negativo hover:border-negativo`}>Rechazar</button>
          </div>
        </div>
      )}

      {final && (
        <div className={`${TARJETA} mt-6`} aria-live="polite">
          <p className="font-menu text-sm text-slate-600">Estado: <strong className="text-titulo">{final.estado}</strong></p>
          <p className="mt-2">{final.mensaje}</p>
          {final.texto && <blockquote className="mt-3 border-l-4 border-acento pl-4 text-slate-600">{final.texto}</blockquote>}
        </div>
      )}
    </>
  )
}