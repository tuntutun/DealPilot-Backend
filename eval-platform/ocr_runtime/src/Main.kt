import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import com.dealpilot.mobile.PaddleOcr
import java.io.File
import javax.imageio.ImageIO
import java.util.Base64

fun main(args: Array<String>) {
    val root=File(args[0]);val env=OrtEnvironment.getEnvironment()
    val detOpts=OrtSession.SessionOptions().apply { setIntraOpNumThreads(4) }
    val recOpts=OrtSession.SessionOptions().apply { setIntraOpNumThreads(1) }
    env.createSession(File(root,"v6_tiny_det.onnx").readBytes(),detOpts).use { det ->
        env.createSession(File(root,"v6_tiny_rec.onnx").readBytes(),recOpts).use { rec ->
            val dictionary=File(root,"v6_tiny_dict.txt").readText().split("\n").dropLast(1)
            val engine=PaddleOcr(env,det,rec,dictionary,recWorkers=4)
            val image=ImageIO.read(File(args[1]))?:error("Image unreadable")
            val pixels=image.getRGB(0,0,image.width,image.height,null,0,image.width)
            val start=System.nanoTime();val lines=engine.read(pixels,image.width,image.height)
            println("META\t${image.width}\t${image.height}\t${(System.nanoTime()-start)/1000000}")
            for(line in lines) println("LINE\t${line.bounds.joinToString(",")}\t${line.score}\t${Base64.getEncoder().encodeToString(line.text.toByteArray(Charsets.UTF_8))}")
        }
    }
    detOpts.close();recOpts.close()
    kotlin.system.exitProcess(0)
}
